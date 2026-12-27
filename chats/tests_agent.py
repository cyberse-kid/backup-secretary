import json
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import patch, MagicMock

import httpx
from django.test import SimpleTestCase

import notifications.fcm_service  # noqa: F401  (el patch lo necesita importado)
from chats import agent_tools, groq_service, repository
from chats.services import control
from chats.views import webhook

CTX = {
    'tenant_id': 't1', 'contact_phone': '+56912345678', 'contact_name': 'Ana',
    'interaction_id': 'i1', 'session_id': 't1_+56912345678',
}


def _tool_call(name, args, call_id='c1'):
    return SimpleNamespace(
        id=call_id,
        function=SimpleNamespace(name=name, arguments=json.dumps(args)),
    )


def _completion(content=None, tool_calls=None):
    msg = SimpleNamespace(content=content, tool_calls=tool_calls)
    return SimpleNamespace(choices=[SimpleNamespace(message=msg)])


def _run(side_effect, context=CTX, enabled=True, message='hola'):
    """Ejecuta get_response con Groq y repositorio mockeados."""
    client = MagicMock()
    client.chat.completions.create.side_effect = side_effect
    with patch.object(groq_service, '_client', client), \
            patch.object(groq_service, '_build_messages',
                         return_value=[{'role': 'system', 'content': 'x'},
                                       {'role': 'user', 'content': message}]), \
            patch.object(groq_service, '_tenant_config', return_value=(enabled, '', '')), \
            patch.object(agent_tools, 'set_lead_data') as set_lead, \
            patch.object(agent_tools, 'remember_contact'), \
            patch.object(agent_tools, 'get_contact_memory', return_value=None), \
            patch.object(agent_tools, '_name_appointment'), \
            patch.object(groq_service, 'get_contact_memory', return_value=None), \
            patch('chats.agenda.agenda_prompt', return_value=''), \
            patch('chats.agenda.get_settings', return_value={'enabled': False}), \
            patch('chats.services.control.pause_for_command') as pause:
        result = groq_service.get_response('s', message, context)
    return result, client, set_lead, pause


class AgentLoopTests(SimpleTestCase):
    def test_registrar_lead_completo(self):
        args = {'interes': 'tienda online', 'rubro': 'ropa', 'presupuesto': '400000', 'nombre': 'Carla',
                'preferencia_contacto': 'whatsapp', 'completo': True}
        result, client, set_lead, _ = _run([
            _completion(tool_calls=[_tool_call('registrar_lead', args)]),
            _completion('Perfecto'),
        ])
        self.assertTrue(result['is_lead'])
        self.assertTrue(result['interview_complete'])
        self.assertFalse(result['handoff'])
        self.assertEqual(result['response'], 'Perfecto')
        set_lead.assert_called_once()
        # el segundo llamado incluye el mensaje tool
        second = client.chat.completions.create.call_args_list[1].kwargs['messages']
        self.assertEqual(second[-1]['role'], 'tool')

    def test_registrar_lead_parcial_no_completa(self):
        result, *_ = _run([
            _completion(tool_calls=[_tool_call('registrar_lead', {'interes': 'pan por mayor'})]),
            _completion('ok'),
        ])
        self.assertTrue(result['is_lead'])
        self.assertFalse(result['interview_complete'])

    def test_derivar_a_humano(self):
        result, _, _, pause = _run([
            _completion(tool_calls=[_tool_call('derivar_a_humano', {'motivo': 'molesto'})]),
            _completion('Una persona te contactará'),
        ])
        pause.assert_called_once()
        self.assertTrue(result['handoff'])

    def test_agente_desactivado_usa_chatbot(self):
        result, client, *_ = _run(
            [_completion('Dime tu presupuesto')], enabled=False,
            message='quiero cotizar',
        )
        self.assertNotIn('tools', client.chat.completions.create.call_args.kwargs)
        self.assertTrue(result['is_lead'])  # por keywords
        self.assertFalse(result['handoff'])

    @patch.object(groq_service, 'get_contact_memory', new=lambda *a: None)
    def test_tenant_inexistente_usa_chatbot(self):
        # _agent_enabled real, con la consulta al Tenant mockeada sin resultados
        client = MagicMock()
        client.chat.completions.create.return_value = _completion('hola')
        qs = MagicMock()
        qs.filter.return_value.values_list.return_value.first.return_value = None
        with patch.object(groq_service, '_client', client), \
                patch.object(groq_service, '_build_messages',
                             return_value=[{'role': 'system', 'content': 'x'},
                                           {'role': 'user', 'content': 'hola'}]), \
                patch('chats.models.Tenant.objects', qs):
            result = groq_service.get_response('s', 'hola', CTX)
        self.assertNotIn('tools', client.chat.completions.create.call_args.kwargs)
        self.assertFalse(result['handoff'])

    def test_sin_contexto_usa_chatbot(self):
        _, client, *_ = _run([_completion('hola')], context=None)
        self.assertNotIn('tools', client.chat.completions.create.call_args.kwargs)

    def test_groq_falla_cae_a_chatbot(self):
        result, client, *_ = _run([RuntimeError('boom')] * 3 + [_completion('Respuesta chatbot')])
        self.assertIn('no puedes agendar',
                      client.chat.completions.create.call_args.kwargs['messages'][0]['content'])
        self.assertEqual(result['response'], 'Respuesta chatbot')
        self.assertFalse(result['handoff'])
        self.assertNotIn('tools', client.chat.completions.create.call_args.kwargs)

    def test_falla_en_ronda_2_conserva_handoff(self):
        result, _, _, pause = _run([
            _completion(tool_calls=[_tool_call('derivar_a_humano', {})]),
            RuntimeError('boom'),
        ])
        pause.assert_called_once()
        self.assertTrue(result['handoff'])
        self.assertEqual(result['response'], groq_service.FALLBACK_TEXT)

    def test_sin_respuesta_tras_herramientas_pasa_al_siguiente_modelo(self):
        for fallo in (RuntimeError('429'), _completion('')):
            result, client, *_ = _run([
                _completion(tool_calls=[_tool_call('solicitar_llamada', {})]),
                fallo,
                _completion('Te contactamos pronto'),
            ])
            self.assertEqual(result['response'], 'Te contactamos pronto')
            self.assertTrue(result['wants_call'])
            calls = [c.kwargs for c in client.chat.completions.create.call_args_list]
            self.assertEqual(calls[2]['model'], groq_service.FALLBACK_MODELS[0])
            self.assertIs(calls[2]['messages'], calls[1]['messages'])  # mismo hilo

    def test_sin_cupo_por_minuto_espera_y_reintenta(self):
        def limit(seconds):
            return groq_service.RateLimitError('429', body=None, response=httpx.Response(
                429, headers={'retry-after': str(seconds)}, request=httpx.Request('POST', 'http://x')))
        with patch.object(groq_service.time, 'sleep') as sleep:
            result, *_ = _run([limit(12), limit(3), limit(9), _completion('Hola')])
            sleep.assert_called_once_with(3)
            self.assertEqual((result['response'], result['mode']), ('Hola', 'agente'))
            sleep.reset_mock()
            with self.assertRaises(groq_service.RateLimitError):  # cupo diario: no espera
                _run([limit(3600)] * 6)
            sleep.assert_not_called()

    def test_llamada_escrita_como_texto_no_llega_al_cliente(self):
        leak = '<tool_call>\n<function=agendar_cita>\n</tool_call>'
        result, *_ = _run([_completion(leak), _completion('Hola')])
        self.assertEqual(result['response'], 'Hola')
        result, *_ = _run([_completion(leak) for _ in range(3)])
        self.assertEqual(result['response'], groq_service.FALLBACK_TEXT)

    def test_agota_todos_los_modelos_en_orden(self):
        with self.settings(GROQ_MODEL='principal'):
            result, client, *_ = _run(
                [RuntimeError('429'), RuntimeError('429'), _completion('Hola')])
        self.assertEqual([c.kwargs['model'] for c in client.chat.completions.create.call_args_list],
                         ['principal', *groq_service.FALLBACK_MODELS])
        self.assertEqual((result['response'], result['mode']), ('Hola', 'agente'))

    def test_pausa_usa_mismas_claves_que_is_contact_paused(self):
        from chats.services import control
        for phone, name in [('+56912345678', 'Ana'), ('Ana Pérez', 'Ana Pérez')]:
            ctx = dict(CTX, contact_phone=phone, contact_name=name)
            paused = []
            with patch.object(control, 'pause_contact',
                              side_effect=lambda t, k, *a, **kw: paused.append(k)):
                agent_tools.execute_tool('derivar_a_humano', {}, ctx)
            # cada clave que revisa _is_contact_paused debe estar pausada
            for key in control._contact_keys(phone, name):
                self.assertIn(key, paused)

    def test_tope_de_rondas(self):
        calls = [_completion(tool_calls=[_tool_call('solicitar_llamada', {}, f'c{i}')])
                 for i in range(5)]
        result, client, *_ = _run(calls)
        create = client.chat.completions.create
        self.assertEqual(create.call_count, 6)  # 4 rondas; la última, sin texto, prueba los 3 modelos
        self.assertNotIn('tools', create.call_args_list[-1].kwargs)
        self.assertTrue(result['wants_call'])
        self.assertEqual(result['response'], groq_service.FALLBACK_TEXT)

    def test_herramienta_desconocida(self):
        result, *_ = _run([
            _completion(tool_calls=[_tool_call('inventada', {})]),
            _completion('ok'),
        ])
        self.assertEqual(result['response'], 'ok')
        self.assertFalse(result['is_lead'])

    def test_execute_tool_no_lanza(self):
        self.assertIn('error', agent_tools.execute_tool('nada', {}, CTX))
        self.assertIn('error', agent_tools.execute_tool('registrar_lead', {}, CTX))
        self.assertIn('error', agent_tools.execute_tool('registrar_lead', 'x', CTX))


class ContactMemoryTests(SimpleTestCase):
    def test_ficha_va_en_el_prompt(self):
        doc = {'lead': {'rubro': 'Peluquería', 'presupuesto': '60.000 CLP'},
               'facts': [{'at': datetime(2026, 12, 1), 'text': 'Se llama Carla'}]}
        with patch.object(groq_service, 'get_contact_memory', return_value=doc) as get, \
                patch.object(groq_service, 'get_session_history', return_value=[]), \
                patch.object(groq_service, '_tenant_config', return_value=(False, 'P', '')), \
                patch.object(groq_service, '_complete', return_value=SimpleNamespace(content='ok')) as complete:
            groq_service.get_response('t1_+569', 'hola', tenant_id='t1')
        get.assert_called_once_with('t1', 't1_+569')
        system = complete.call_args.kwargs['messages'][0]['content']
        for text in ('rubro: Peluquería', '60.000 CLP', '01-12-2026: Se llama Carla'):
            self.assertIn(text, system)

    def test_sin_ficha_o_con_mongo_caido_no_agrega_nada(self):
        with patch.object(groq_service, 'get_contact_memory', side_effect=[None, RuntimeError('x')]):
            self.assertEqual(groq_service._memory_prompt('t', 's'), '')
            self.assertEqual(groq_service._memory_prompt('t', 's'), '')

    def test_recordar_dato_guarda_acotado_y_en_prueba_no_escribe(self):
        with patch.object(agent_tools, 'remember_contact') as remember:
            for executors in (None, agent_tools.DRY_EXECUTORS):
                self.assertEqual(agent_tools.execute_tool(
                    'recordar_dato', {'dato': ' a\n' + 'b' * 500}, CTX, executors), {'ok': True})
            self.assertIn('error', agent_tools.execute_tool('recordar_dato', {'dato': ' '}, CTX))
        remember.assert_called_once()
        self.assertEqual(remember.call_args.args, (CTX['tenant_id'], CTX['session_id']))
        self.assertEqual(len(remember.call_args.kwargs['fact']), agent_tools.MAX_FACT_CHARS)
        self.assertEqual(agent_tools._fact('N/A'), '')

    def test_nombre_sin_interes_se_guarda_y_no_es_lead(self):
        with patch.object(agent_tools, 'remember_contact') as remember, \
                patch.object(agent_tools, '_name_appointment') as cita:
            result = agent_tools.execute_tool('recordar_dato', {'nombre': 'Nicolás'}, CTX)
        self.assertEqual(result, {'ok': True})
        self.assertEqual(remember.call_args.kwargs, {'fact': '', 'lead': {'nombre': 'Nicolás'}})
        cita.assert_called_once()

    def test_registrar_lead_guarda_otros_datos_en_la_ficha(self):
        with patch.object(agent_tools, 'remember_contact') as remember, \
                patch.object(agent_tools, 'get_contact_memory', return_value=None), \
                patch.object(agent_tools, 'set_lead_data') as set_lead:
            agent_tools.execute_tool(
                'registrar_lead', {'interes': 'página web', 'otros_datos': ' Se llama  Carla '}, CTX)
        self.assertEqual(remember.call_args.kwargs['fact'], 'Se llama Carla')
        self.assertEqual(remember.call_args.kwargs['lead'], set_lead.call_args.args[1])

    def test_lead_vacio_no_pisa_lo_guardado(self):
        with patch.object(repository, 'col') as col:
            repository.remember_contact('t1', 's', lead={'rubro': 'café', 'presupuesto': ''})
        update = col.return_value.update_one.call_args.args[1]
        self.assertEqual(update['$set']['lead.rubro'], 'café')
        self.assertNotIn('lead.presupuesto', update['$set'])
        self.assertNotIn('$push', update)

    def test_reiniciar_borra_la_ficha_del_tenant(self):
        resets = [
            (lambda: repository.reset_context('t1', 's'), 'delete_one'),
            (lambda: repository.reset_session('t1', 's'), 'delete_one'),
            (lambda: repository.reset_sessions('t1', ['s']), 'delete_many'),
            (lambda: repository.reset_tenant('t1'), 'delete_many'),
        ]
        for reset, method in resets:
            cols = {repository.MEMORY_COLLECTION: MagicMock(), repository.COLLECTION: MagicMock()}
            cols[repository.COLLECTION].update_many.return_value.matched_count = 1
            with patch.object(repository, 'col', side_effect=cols.__getitem__):
                reset()
            query = getattr(cols[repository.MEMORY_COLLECTION], method).call_args.args[0]
            self.assertEqual(query['tenant_id'], 't1')


class WebhookHandoffTests(SimpleTestCase):
    def _process(self, result, count=1):
        data = {'contact_phone': '+56912345678', 'contact_name': 'Ana', 'message': 'quiero un humano'}
        with patch.object(webhook, '_is_contact_paused', return_value=False), \
                patch.object(webhook, '_parse_reset_command', return_value=None), \
                patch.object(webhook, '_parse_control_command', return_value=None), \
                patch.object(webhook, 'is_recent_outgoing', return_value=False), \
                patch.object(webhook, 'find_last_bot_response', return_value=None), \
                patch.object(webhook, 'find_recent_bot_response', return_value=None), \
                patch.object(webhook, 'find_recent_by_text', return_value=None), \
                patch.object(webhook, 'create_interaction'), \
                patch.object(control, 'count_recent_messages',
                             side_effect=lambda s, minutes: count if minutes == 60 else 1), \
                patch.object(control, 'pause_contact') as self.pause, \
                patch.object(webhook, 'update_bot_response'), \
                patch.object(webhook, 'get_response', return_value=result) as gr, \
                patch('notifications.fcm_service.notify_new_lead') as notify:
            payload = webhook.process_whatsapp_message('t1', data)
        return payload, gr, notify

    def test_handoff_notifica(self):
        payload, gr, notify = self._process({
            'response': 'ok', 'is_lead': True, 'wants_call': False,
            'interview_complete': False, 'handoff': True,
        })
        self.assertTrue(payload['handoff'])
        notify.assert_called_once()
        self.assertEqual(notify.call_args.kwargs['title'],
                         'Cliente pide hablar con una persona')
        self.assertEqual(gr.call_args.kwargs['context']['tenant_id'], 't1')
        self.pause.assert_not_called()

    def test_bucle_pausa_avisa_y_no_usa_la_ia(self):
        ok = {'response': 'ok', 'is_lead': False, 'wants_call': False, 'interview_complete': False}
        payload, gr, notify = self._process(ok, count=30)
        gr.assert_not_called()
        notify.assert_called_once()
        self.assertEqual(payload['reply'], control.LOOP_TEXT)
        self.assertEqual(self.pause.call_args.args[:2], ('t1', '912345678'))
        self.assertEqual(self.pause.call_args.kwargs['minutes'], 60)
        # Bajo el límite, o reactivado por el negocio, sigue respondiendo.
        for count in (29, 31):
            self.assertEqual(self._process(ok, count=count)[0]['reply'], 'ok')
            self.pause.assert_not_called()

    def test_bucle_lento_se_corta_por_el_limite_diario(self):
        with patch.object(control, 'count_recent_messages',
                          side_effect=lambda s, minutes: 5 if minutes == 60 else 80), \
                patch.object(control, 'pause_contact') as pause:
            self.assertTrue(control.stop_if_loop('t1', 's', '+56912345678', 'Ana'))
        self.assertEqual(pause.call_args.kwargs['minutes'], 24 * 60)


class BusinessInfoYRespuestaVaciaTests(SimpleTestCase):
    def _run_bot(self, config):
        client = MagicMock()
        client.chat.completions.create.return_value = _completion('ok')
        with patch.object(groq_service, '_client', client):
            groq_service.run_bot('t', [], 'hola', tenant_config=config)
        return client.chat.completions.create.call_args.kwargs['messages'][0]['content']

    def test_business_info_va_en_el_system(self):
        system = self._run_bot((False, '', 'Carta: Latte $3.000'))
        self.assertIn('Latte $3.000', system)

    def test_sin_business_info_system_intacto(self):
        self.assertEqual(self._run_bot((False, '', '')), groq_service.SYSTEM_PROMPT)

    def test_contenido_vacio_o_none_usa_fallback(self):
        for content in (None, ''):
            client = MagicMock()
            client.chat.completions.create.return_value = _completion(content)
            with patch.object(groq_service, '_client', client):
                result = groq_service._chatbot_response(
                    [{'role': 'user', 'content': 'hola'}], 'hola')
            self.assertEqual(result['response'], groq_service.FALLBACK_TEXT)

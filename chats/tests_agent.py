import json
from types import SimpleNamespace
from unittest.mock import patch, MagicMock

from django.test import SimpleTestCase

import notifications.fcm_service  # noqa: F401  (el patch lo necesita importado)
from chats import agent_tools, groq_service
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
            patch('chats.services.control.pause_for_command') as pause:
        result = groq_service.get_response('s', message, context)
    return result, client, set_lead, pause


class AgentLoopTests(SimpleTestCase):
    def test_registrar_lead_completo(self):
        args = {'rubro': 'ropa', 'tipo_pagina': 'tienda',
                'presupuesto': '400000', 'preferencia_contacto': 'whatsapp'}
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
            _completion(tool_calls=[_tool_call('registrar_lead', {'rubro': 'ropa'})]),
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

    def test_tope_de_tres_rondas(self):
        calls = [_completion(tool_calls=[_tool_call('solicitar_llamada', {}, f'c{i}')])
                 for i in range(5)]
        result, client, *_ = _run(calls)
        create = client.chat.completions.create
        self.assertEqual(create.call_count, 5)  # 3 rondas; la última, sin texto, prueba los 3 modelos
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


class WebhookHandoffTests(SimpleTestCase):
    def _process(self, result):
        data = {'contact_phone': '+56912345678', 'contact_name': 'Ana', 'message': 'quiero un humano'}
        with patch.object(webhook, '_is_contact_paused', return_value=False), \
                patch.object(webhook, '_parse_reset_command', return_value=None), \
                patch.object(webhook, '_parse_control_command', return_value=None), \
                patch.object(webhook, 'is_recent_outgoing', return_value=False), \
                patch.object(webhook, 'find_last_bot_response', return_value=None), \
                patch.object(webhook, 'find_recent_bot_response', return_value=None), \
                patch.object(webhook, 'find_recent_by_text', return_value=None), \
                patch.object(webhook, 'create_interaction'), \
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

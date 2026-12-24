import copy
import json
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import SimpleTestCase, override_settings
from rest_framework.test import APIRequestFactory, force_authenticate

from notifications import fcm_service
from chats import agenda, agent_tools, groq_service
from chats.management.commands import send_reminders
from chats.views import RegisterDeviceView, appointments as views

NOW = datetime(2026, 12, 22, 13, 0, tzinfo=timezone.utc)  # martes 22, 10:00 en Chile
CONFIG = {'enabled': True, 'days': [1, 2, 3, 4, 5], 'start': '09:00', 'end': '18:00',
          'duration': 60, 'reminder_minutes': 120, 'holidays_off': True, 'blocked_dates': []}
CTX = {'tenant_id': 't1', 'session_id': 's1', 'contact_phone': '+56912345678',
       'contact_name': 'Carla', 'interaction_id': 'i1'}
OPS = {'$ne': lambda a, b: a != b, '$lt': lambda a, b: a is not None and a < b,
       '$lte': lambda a, b: a is not None and a <= b, '$gt': lambda a, b: a is not None and a > b,
       '$gte': lambda a, b: a is not None and a >= b}


class FakeCollection:
    """Lo mínimo de Mongo que usa la agenda."""
    def __init__(self):
        self.docs = {}

    def _match(self, query):
        def ok(doc):
            return all(
                all(OPS[op](doc.get(k), v) for op, v in cond.items()) if isinstance(cond, dict)
                else doc.get(k) == cond for k, cond in query.items())
        return [d for d in self.docs.values() if ok(d)]

    def find(self, query):
        found = [copy.deepcopy(d) for d in self._match(query)]

        class Cursor(list):
            def sort(self, key, _): return Cursor(sorted(self, key=lambda d: d[key]))
        return Cursor(found)

    def find_one(self, query, sort=None):
        found = self.find(query)
        found = found.sort(*sort[0]) if sort else found
        return found[0] if found else None

    def insert_one(self, doc):
        self.docs[doc['_id']] = copy.deepcopy(doc)

    def update_one(self, query, update, upsert=False):
        found = self._match(query)
        if not found and upsert:
            found = [self.docs.setdefault(query['_id'], {'_id': query['_id']})]
        for doc in found[:1]:
            doc.update(update.get('$set', {}))
            for key, value in update.get('$push', {}).items():
                doc.setdefault(key, []).append(value)

    def find_one_and_update(self, query, update, return_document=None):
        found = self._match(query)
        if not found:
            return None
        self.update_one({'_id': found[0]['_id']}, update)
        return copy.deepcopy(self.docs[found[0]['_id']])


@contextmanager
def fake_agenda(config=CONFIG, now=NOW):
    cols = {agenda.APPOINTMENTS: FakeCollection(), agenda.SETTINGS: FakeCollection(),
            agenda.INTERACTIONS: FakeCollection()}
    if config:
        cols[agenda.SETTINGS].docs['t1'] = {'_id': 't1', **config}
    clock = SimpleNamespace(now=now)
    fichas = {}

    def remember(tenant_id, session_id, fact='', lead=None):
        fichas.setdefault(session_id, {'lead': {}})['lead'].update({k: v for k, v in (lead or {}).items() if v})

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return clock.now.astimezone(tz)

    with patch.object(agenda, 'col', cols.__getitem__), \
            patch.object(agenda, '_now', lambda: clock.now), \
            patch.object(agent_tools, 'remember_contact', remember), \
            patch.object(agent_tools, 'get_contact_memory', lambda t, s: fichas.get(s)), \
            patch.object(agent_tools, 'set_lead_data'), \
            patch.object(agent_tools, 'datetime', Clock), patch.object(views, 'datetime', Clock), \
            patch('notifications.fcm_service.notify_tenant', return_value=1) as push:
        yield SimpleNamespace(cols=cols, clock=clock, push=push,
                              citas=cols[agenda.APPOINTMENTS].docs)


def _book(hora='16:00', fecha='2026-12-23', ctx=CTX, executors=None, **extra):
    return agent_tools.execute_tool(
        'agendar_cita', {'fecha': fecha, 'hora': hora, 'tipo': 'reunion', **extra}, ctx, executors)


class AgendaToolTests(SimpleTestCase):
    def test_agenda_y_avisa_al_dueno(self):
        with fake_agenda() as f:
            result = _book(motivo='comprar pan')
            self.assertTrue(result['ok'])
            self.assertEqual(result['agendada'], 'miércoles 23-12-2026 a las 16:00')
            doc, = f.citas.values()
        self.assertEqual(doc['starts_at'], datetime(2026, 12, 23, 19, 0, tzinfo=timezone.utc))
        self.assertEqual((doc['contact_name'], doc['reason'], doc['source']), ('Carla', 'comprar pan', 'agente'))
        f.push.assert_called_once()
        self.assertEqual(f.push.call_args.args[3]['type'], 'new_appointment')

    def test_hora_ocupada_ofrece_otras_y_otro_cliente_no_la_pisa(self):
        with fake_agenda() as f:
            _book()
            result = _book(ctx={**CTX, 'session_id': 's2'})
            self.assertEqual(len(f.citas), 1)
        self.assertIn('error', result)
        free = result['horas_libres']['miércoles 2026-12-23']
        self.assertNotIn('16:00', free)
        self.assertIn('15:00', free)

    def test_pedir_otra_hora_mueve_la_cita_y_rearma_el_recordatorio(self):
        with fake_agenda() as f:
            _book()
            next(iter(f.citas.values()))['reminded_at'] = NOW
            self.assertTrue(_book('17:00')['ok'])
            doc, = f.citas.values()
        self.assertEqual(doc['starts_at'].hour, 20)
        self.assertIsNone(doc['reminded_at'])

    def test_rechaza_fuera_de_horario_pasado_y_formato(self):
        with fake_agenda() as f:
            for args in (('20:00',), ('09:30',), ('09:00', '2026-12-22'), ('10:00', '2026-12-26'),
                         ('10:00', '2027-06-01'), ('mañana',), (None,)):
                self.assertIn('error', _book(*args), args)
            self.assertEqual(f.citas, {})

    def test_fecha_que_no_calza_con_el_dia_no_se_agenda(self):
        with fake_agenda() as f:
            self.assertIn('es miércoles, no martes', _book(dia='martes')['error'])
            self.assertEqual(f.citas, {})
            self.assertTrue(_book(dia='miércoles', nombre='Cliente')['ok'])
            self.assertEqual(next(iter(f.citas.values()))['contact_name'], 'Carla')

    def test_apagada_no_agenda_ni_ofrece_herramientas(self):
        with fake_agenda(config=None) as f:
            self.assertIn('error', _book())
            self.assertEqual(agenda.agenda_prompt('t1', 's1'), '')
            self.assertEqual(f.citas, {})

    def test_modo_prueba_no_escribe(self):
        with fake_agenda() as f:
            self.assertTrue(_book(executors=agent_tools.DRY_EXECUTORS)['ok'])
            self.assertEqual(f.citas, {})
            f.push.assert_not_called()

    def test_cancelar_libera_la_hora(self):
        with fake_agenda() as f:
            self.assertIn('error', agent_tools.execute_tool('cancelar_cita', {}, CTX))
            _book()
            self.assertTrue(agent_tools.execute_tool('cancelar_cita', {}, CTX)['ok'])
            self.assertEqual([d['status'] for d in f.citas.values()], ['cancelada'])
            self.assertTrue(_book(ctx={**CTX, 'session_id': 's2'})['ok'])

    def test_aviso_caido_no_parece_error(self):
        with fake_agenda() as f:
            f.push.side_effect = RuntimeError('fcm')
            self.assertTrue(_book()['ok'])

    def test_el_agente_recibe_fecha_y_herramientas_de_agenda(self):
        with fake_agenda(), patch.object(groq_service, '_complete',
                                         return_value=SimpleNamespace(content='ok', tool_calls=None)) as complete:
            _book()
            groq_service.run_bot('t1', [], 'hola', CTX, tenant_config=(True, 'P', ''))
        kwargs = complete.call_args.kwargs
        self.assertIn('agendar_cita', [t['function']['name'] for t in kwargs['tools']])
        system = kwargs['messages'][0]['content']
        self.assertIn('martes 2026-12-22 10:00', system)
        self.assertIn('viernes 2026-12-25 (no se atiende)', system)
        self.assertIn('jueves 2026-12-24,', system)
        self.assertIn('ya tiene reunion el miércoles 23-12-2026 a las 16:00', system)


class ReminderTests(SimpleTestCase):
    def _tenant(self, number='123'):
        return patch('chats.models.Tenant.objects', **{
            'filter.return_value.first.return_value':
                SimpleNamespace(name='Panadería Víctor', whatsapp_phone_number_id=number)})

    def _run(self, f, minutes_before=119):
        f.clock.now = datetime(2026, 12, 23, 19, 0, tzinfo=timezone.utc) - timedelta(minutes=minutes_before)
        with patch('chats.whatsapp_cloud.send_text', return_value=True) as text, \
                patch('chats.whatsapp_cloud.send_template', return_value=True) as template:
            sent = agenda.send_due_reminders()
        return sent, text, template

    def test_avisa_una_sola_vez_y_solo_cuando_toca(self):
        with fake_agenda() as f, self._tenant():
            _book()
            f.push.reset_mock()
            self.assertEqual(self._run(f, 121)[0], 0)
            self.assertEqual(self._run(f)[0], 1)
            self.assertEqual(self._run(f)[0], 0)
            f.push.assert_called_once()

    def test_cliente_dentro_de_24h_recibe_texto_y_queda_en_el_panel(self):
        with fake_agenda() as f, self._tenant():
            f.cols[agenda.INTERACTIONS].insert_one(
                {'_id': 'i1', 'tenant_id': 't1', 'session_id': 's1', 'created_at': NOW + timedelta(hours=5)})
            _book()
            _, text, template = self._run(f)
            action, = f.cols[agenda.INTERACTIONS].docs['i1']['agent_actions']
        self.assertEqual(text.call_args.args[0], '56912345678')
        self.assertIn('Panadería Víctor', text.call_args.args[1])
        self.assertEqual(text.call_args.kwargs, {'phone_number_id': '123'})
        template.assert_not_called()
        self.assertEqual(action['kind'], 'recordatorio')
        self.assertEqual(json.loads(action['arguments'])['enviado_por'], 'app y whatsapp')

    def test_pasadas_24h_solo_con_plantilla(self):
        for name, called in (('', False), ('recordatorio_cita', True)):
            with fake_agenda() as f, self._tenant(), override_settings(WHATSAPP_REMINDER_TEMPLATE=name):
                _book()
                _, text, template = self._run(f)
            text.assert_not_called()
            self.assertEqual(template.called, called)

    def test_sin_numero_propio_no_escribe_desde_el_de_otro(self):
        with fake_agenda() as f, self._tenant(number=''), \
                override_settings(WHATSAPP_REMINDER_TEMPLATE='recordatorio_cita'):
            _book()
            _, text, template = self._run(f)
        text.assert_not_called()
        template.assert_not_called()

    def test_canceladas_y_agendadas_dentro_del_plazo_no_avisan(self):
        with fake_agenda() as f, self._tenant():
            _book('11:00', '2026-12-22')  # falta una hora: menos que el plazo de aviso
            self.assertIsNone(next(iter(f.citas.values()))['remind_at'])
            _book()
            agent_tools.execute_tool('cancelar_cita', {}, CTX)
            self.assertEqual(self._run(f)[0], 0)


class CallRequestTests(SimpleTestCase):
    """Pedir una llamada, o preferirla al registrar el lead, siempre lleva a preguntar cuándo."""
    LEAD = {'interes': 'página web', 'preferencia_contacto': 'llamada', 'completo': True}

    def _lead(self, **changes):
        return agent_tools.execute_tool('registrar_lead', {**self.LEAD, **changes}, CTX)

    def test_con_agenda_ofrece_horas_hasta_que_queda_agendada(self):
        with fake_agenda():
            for result in (self._lead(), agent_tools.execute_tool('solicitar_llamada', {}, CTX)):
                self.assertTrue(result['wants_call'])
                self.assertTrue(result['horas_libres'])
                self.assertIn('agendar_cita', result['instruccion'])
            self.assertNotIn('instruccion', self._lead(preferencia_contacto='whatsapp'))
            _book()
            self.assertNotIn('instruccion', self._lead())

    def test_sin_agenda_pregunta_cuando_y_no_confirma(self):
        with fake_agenda(config={**CONFIG, 'enabled': False}):
            result = self._lead()
        self.assertNotIn('horas_libres', result)
        self.assertIn('No confirmes la hora', result['instruccion'])

    def test_si_falla_la_agenda_no_se_pierde_el_pedido(self):
        with patch.object(agenda, 'get_settings', side_effect=RuntimeError('mongo')):
            self.assertTrue(agent_tools.execute_tool('solicitar_llamada', {}, CTX)['wants_call'])


class FalseBookingTests(SimpleTestCase):
    """El bot no puede decirle al cliente que quedó agendado si no hay cita guardada."""

    def _reply(self, *texts, booked=None):
        msgs = [SimpleNamespace(content=t, tool_calls=None) for t in texts]
        with patch.object(groq_service, '_complete', side_effect=msgs) as complete, \
                patch.object(agent_tools, 'get_contact_memory', return_value=None), \
                patch.object(agenda, 'agenda_prompt', return_value='AGENDA'), \
                patch.object(agenda, 'next_for_contact', return_value=booked):
            result = groq_service._agent_response([{'role': 'system', 'content': 'x'}], 'hola', CTX)
        return result['response'], complete.call_count

    def test_afirmacion_falsa_se_corrige_antes_de_responder(self):
        self.assertEqual(self._reply('Agendamos una llamada el lunes.', '¿Qué hora te acomoda?'),
                         ('¿Qué hora te acomoda?', 2))
        self.assertEqual(self._reply(*['Quedó agendada.'] * 4), (groq_service.UNBOOKED_TEXT, 4))

    def test_no_toca_respuestas_correctas(self):
        for text in ('¿La dejo agendada para el lunes?', 'Aún no está agendada.', 'Hola, ¿qué necesitas?'):
            self.assertEqual(self._reply(text), (text, 1))
        self.assertEqual(self._reply('Tu cita está agendada.', booked={'_id': '1'}), ('Tu cita está agendada.', 1))


class ClientNameTests(SimpleTestCase):
    def _lead(self, **extra):
        return agent_tools.execute_tool('registrar_lead', {'interes': 'web', 'completo': True, **extra}, CTX)

    def test_sin_nombre_no_esta_completo_y_se_pide(self):
        with fake_agenda():
            missing = self._lead()
            self.assertFalse(missing['interview_complete'])
            self.assertIn('nombre', missing['falta'])
            self.assertIn('pregúntale su nombre', _book()['instruccion'])
            self.assertTrue(self._lead(nombre='Pedro')['interview_complete'])
            self.assertTrue(self._lead()['interview_complete'])  # ya quedó en la ficha

    def test_el_nombre_llega_a_la_cita_antes_o_despues_de_agendar(self):
        with fake_agenda() as f:
            _book()
            self._lead(nombre='Pedro')
            self.assertEqual([c['contact_name'] for c in f.citas.values()], ['Pedro'])
        with fake_agenda() as f:
            self._lead(nombre='Pedro')
            self.assertNotIn('nombre', _book()['instruccion'])
            self.assertEqual([c['contact_name'] for c in f.citas.values()], ['Pedro'])

    def test_se_presenta_solo_en_el_primer_mensaje(self):
        with fake_agenda():
            self.assertIn('primer mensaje: parte', groq_service._turn_notes([], CTX))
            self._lead(nombre='Pedro')
            notes = groq_service._turn_notes([{'role': 'assistant', 'content': 'Hola'}], CTX)
            self.assertNotIn('primer mensaje', notes)
            self.assertNotIn('nombre del cliente', notes)

    def test_la_respuesta_siempre_dice_cuando_quedo(self):
        def reply(text, when='jueves 24-12-2026 a las 16:00'):
            return groq_service._confirm_booking(
                text, [{'name': 'agendar_cita', 'result': {'ok': True, 'agendada': when}}])
        self.assertIn('jueves 24-12-2026 a las 16:00. ¡Perfecto!', reply('¡Perfecto!'))
        for text in ('Listo, jueves a las 16:00', 'Quedamos a las 4 de la tarde', 'Jueves a las **4** pm'):
            self.assertEqual(reply(text), text)
        self.assertEqual(groq_service._confirm_booking('Hola', []), 'Hola')


class InventedPriceTests(SimpleTestCase):
    INFO = [{'role': 'system', 'content': 'Tienda desde $180.000. App: 250 mil. Pan $2.200 el kilo. Bot 25000 al mes.'},
            {'role': 'assistant', 'content': 'La integración vale $33.333'},
            {'role': 'user', 'content': 'tengo 90 lucas'}]

    def test_solo_acepta_montos_conocidos_o_calculados(self):
        for ok in ('Parte en $180.000', 'desde 180 mil', '$250.000 CLP', 'Las dos: $430.000', '20 kilos son $44.000',
                   'Con tus $90.000 alcanza', 'son 25.000 pesos', 'El lunes 28 a las 10:00', 'Atendemos 24/7'):
            self.assertFalse(groq_service._invented_price(ok, self.INFO), ok)
        for bad in ('Mercado Libre entre $30.001 y $50.001', 'unos 47 mil', '$33.333', 'cuesta 1.234.567 pesos'):
            self.assertTrue(groq_service._invented_price(bad, self.INFO), bad)

    def test_se_corrige_antes_de_responder(self):
        msgs = [SimpleNamespace(content=t, tool_calls=None) for t in ['Vale $77.777'] * 4]
        with patch.object(groq_service, '_complete', side_effect=msgs) as complete, \
                patch.object(agent_tools, 'get_contact_memory', return_value=None), \
                patch.object(agenda, 'agenda_prompt', return_value=''):
            result = groq_service._agent_response(
                [{'role': 'system', 'content': 'x'}, {'role': 'user', 'content': 'precio?'}], 'precio?', CTX)
        self.assertEqual((result['response'], complete.call_count), (groq_service.UNKNOWN_PRICE_TEXT, 4))
        with patch.object(groq_service, '_complete', return_value=msgs[0]):  # respaldo sin herramientas
            self.assertEqual(groq_service._chatbot_response([{'role': 'user', 'content': 'x'}], 'x')['response'],
                             groq_service.UNKNOWN_PRICE_TEXT)


class DeviceTests(SimpleTestCase):
    def test_se_registra_por_celular_y_no_por_cuenta(self):
        user = SimpleNamespace(is_authenticated=True, vendedor='v2')
        request = APIRequestFactory().post('/x/', {'fcm_token': 'cel1'}, format='json')
        force_authenticate(request, user=user)
        with patch('chats.models.DeviceToken.objects') as objects:
            self.assertEqual(RegisterDeviceView.as_view()(request).status_code, 200)
        objects.update_or_create.assert_called_once_with(
            token='cel1', defaults={'vendedor': 'v2', 'is_active': True})

    def test_un_celular_dado_de_baja_no_impide_avisar_a_los_demas(self):
        gone = fcm_service.messaging.UnregisteredError('x')
        with patch('chats.models.DeviceToken.objects') as objects, \
                patch.object(fcm_service, '_init_firebase', return_value=True), \
                patch.object(fcm_service, 'send_push', side_effect=[gone, 'ok']):
            objects.filter.return_value.values_list.return_value = ['viejo', 'nuevo']
            self.assertEqual(fcm_service.notify_tenant('t1', 'a', 'b', {}), 1)
        objects.filter.assert_called_with(token='viejo')
        objects.filter.return_value.update.assert_called_once_with(is_active=False)


class ReminderLoopTests(SimpleTestCase):
    def test_sigue_tras_un_error_y_se_visita_cada_cinco_minutos(self):
        with patch.object(send_reminders, 'send_due_reminders', side_effect=RuntimeError('mongo')) as send, \
                patch.object(send_reminders.time, 'sleep', side_effect=[None] * 9 + [KeyboardInterrupt]), \
                patch.dict('os.environ', {'WEBSITE_HOSTNAME': 'app.test'}), \
                patch.object(send_reminders.requests, 'get',
                             side_effect=send_reminders.requests.ConnectionError) as get, \
                self.assertLogs(send_reminders.logger), self.assertRaises(KeyboardInterrupt):
            send_reminders.Command().handle(loop=True)
        self.assertEqual(send.call_count, 10)
        self.assertEqual([c.args[0] for c in get.call_args_list], ['https://app.test/api/health/'] * 2)


class AppointmentApiTests(SimpleTestCase):
    def _call(self, view, method='get', data=None, query='', staff=False, tenant='t1', **kwargs):
        make = getattr(APIRequestFactory(), method)
        request = make('/x/' + query) if method == 'get' else make('/x/', data, format='json')
        force_authenticate(request, user=User(username='u', is_staff=staff),
                           token=SimpleNamespace(payload={'tenant_id': tenant}))
        return view.as_view()(request, **kwargs)

    def _create(self, **extra):
        return self._call(views.AppointmentListView, 'post', {
            'starts_at': '2026-12-23T16:00:00-03:00', 'kind': 'reunion', 'contact_name': 'Ana', **extra})

    def test_crear_listar_y_chocar(self):
        with fake_agenda():
            created = self._create()
            self.assertEqual(created.status_code, 201)
            self.assertEqual(created.data['starts_at'], '2026-12-23T16:00:00-03:00')
            self.assertEqual(self._create(starts_at='2026-12-23T16:30:00-03:00').status_code, 409)
            query = '?from=2026-12-23&to=2026-12-23'
            listed = self._call(views.AppointmentListView, query=query)
            self.assertEqual([c['id'] for c in listed.data['results']], [created.data['id']])
            other = self._call(views.AppointmentListView, query=query, tenant='t2')
            self.assertEqual(other.data['results'], [])

    def test_entradas_invalidas(self):
        with fake_agenda():
            for extra in ({'kind': 'x'}, {'contact_name': ' '}, {'starts_at': 'x'},
                          {'starts_at': '2026-12-21T16:00:00-03:00'}):
                self.assertEqual(self._create(**extra).status_code, 400, extra)
            for query in ('', '?from=2026-12-02&to=2026-12-01', '?from=2026-01-01&to=2026-12-31'):
                self.assertEqual(self._call(views.AppointmentListView, query=query).status_code, 400, query)

    def test_cambiar_solo_la_propia_y_sin_choques(self):
        with fake_agenda():
            first, second = self._create().data['id'], self._create(starts_at='2026-12-23T17:00:00-03:00').data['id']

            def change(pk, data, tenant='t1'):
                return self._call(views.AppointmentDetailView, 'patch', data, tenant=tenant, appointment_id=pk).status_code
            self.assertEqual(change(first, {'status': 'cancelada'}, 't2'), 404)
            self.assertEqual(change(second, {'starts_at': '2026-12-23T16:00:00-03:00'}), 409)
            self.assertEqual(change(first, {'status': 'cancelada'}), 200)
            self.assertEqual(change(second, {'starts_at': '2026-12-23T16:00:00-03:00'}), 200)
            self.assertEqual(change(first, {'status': 'agendada'}), 409)
            self.assertEqual(change(first, {}), 400)
            self.assertEqual(change(first, {'status': 'otro'}), 400)

    def test_horario(self):
        with fake_agenda(config=None):
            self.assertFalse(self._call(views.AgendaSettingsView).data['enabled'])
            good = {**CONFIG, 'days': [6, 1, 1]}
            saved = self._call(views.AgendaSettingsView, 'put', good)
            self.assertEqual((saved.status_code, saved.data['days']), (200, [1, 6]))
            self.assertTrue(self._call(views.AgendaSettingsView).data['enabled'])
            for bad in ({'days': []}, {'days': [8]}, {'start': '9:00'}, {'end': '09:30'}, {'end': '24:00'},
                        {'holidays_off': 1}, {'blocked_dates': 'x'}, {'blocked_dates': ['25-12-2026']},
                        {'blocked_dates': [None]}, {'duration': 0}, {'duration': '60'}, {'reminder_minutes': 5}, {'enabled': 'si'}):
                response = self._call(views.AgendaSettingsView, 'put', {**CONFIG, **bad})
                self.assertEqual(response.status_code, 400, bad)

    def test_agenda_de_otro_cliente_solo_staff(self):
        query = '?from=2026-12-23&to=2026-12-23'
        self.assertEqual(self._call(views.AdminClientAppointmentsView, query=query, slug='t1').status_code, 403)
        with fake_agenda(), patch.object(views, 'Tenant') as tenant:
            tenant.objects.filter.return_value.exists.return_value = True
            self.assertEqual(self._call(
                views.AdminClientAppointmentsView, query=query, staff=True, slug='t1').status_code, 200)
            tenant.objects.filter.return_value.exists.return_value = False
            self.assertEqual(self._call(
                views.AdminClientAppointmentsView, query=query, staff=True, slug='x').status_code, 404)

    def test_horario_de_otro_cliente_solo_staff(self):
        view = views.AdminClientAgendaSettingsView
        for method in ('get', 'put'):
            self.assertEqual(self._call(view, method, CONFIG, slug='otro').status_code, 403)
        with fake_agenda(config=None), patch.object(views, 'Tenant') as tenant, \
                patch.object(agenda, 'save_settings', return_value={}) as save:
            tenant.objects.filter.return_value.exists.return_value = True
            self.assertEqual(self._call(view, staff=True, slug='otro').status_code, 200)
            self.assertEqual(self._call(view, 'put', CONFIG, staff=True, slug='otro').status_code, 200)
            self.assertEqual(save.call_args.args[0], 'otro')  # no el tenant del admin
            save.reset_mock()
            tenant.objects.filter.return_value.exists.return_value = False
            self.assertEqual(self._call(view, 'put', CONFIG, staff=True, slug='x').status_code, 404)
            save.assert_not_called()


class FreeSlotTests(SimpleTestCase):
    def test_respeta_dia_horario_y_hora_actual(self):
        with fake_agenda():
            self.assertEqual([f'{s:%H}' for s in agenda.free_slots('t1', date(2026, 12, 22))],
                             ['11', '12', '13', '14', '15', '16', '17'])
            self.assertEqual(agenda.free_slots('t1', date(2026, 12, 26)), [])  # sábado

    def test_no_ofrece_feriados_ni_fechas_bloqueadas(self):
        christmas, monday = date(2026, 12, 25), date(2026, 12, 28)
        with fake_agenda():
            self.assertEqual(agenda.free_slots('t1', christmas), [])
            self.assertIn('error', _book(fecha='2026-12-25'))
            self.assertTrue(agenda.free_slots('t1', monday))
        with fake_agenda(config={**CONFIG, 'holidays_off': False, 'blocked_dates': ['2026-12-28']}):
            self.assertTrue(agenda.free_slots('t1', christmas))
            self.assertEqual(agenda.free_slots('t1', monday), [])

    def test_guardar_desde_una_app_anterior_conserva_los_bloqueos(self):
        old_app = {k: v for k, v in CONFIG.items() if k not in ('holidays_off', 'blocked_dates')}
        with fake_agenda(config={**CONFIG, 'holidays_off': False, 'blocked_dates': ['2026-12-28']}):
            saved = agenda.save_settings('t1', old_app)
        self.assertEqual((saved['holidays_off'], saved['blocked_dates']), (False, ['2026-12-28']))

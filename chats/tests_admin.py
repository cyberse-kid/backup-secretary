import tempfile
from io import StringIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.contrib.auth.models import User
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import SimpleTestCase
from rest_framework.exceptions import AuthenticationFailed
from rest_framework.test import APIRequestFactory, force_authenticate

from chats import agent_tools, groq_service
from chats.services import clients as clients_service
from chats.views import account, admin_clients
from core.jwt import TenantTokenSerializer

# Todos son SimpleTestCase con mocks: la config apunta a Postgres de producción.
STAFF = User(username='nicolas', is_staff=True)
CLIENT = User(username='cliente1', is_staff=False)


def _call(view, user, method='post', data=None, **kwargs):
    request = getattr(APIRequestFactory(), method)('/x/', data or {}, format='json')
    force_authenticate(request, user=user)
    return view.as_view()(request, **kwargs)


def _vendedor(tenant, username='cliente1', is_staff=False):
    return SimpleNamespace(tenant=tenant, user=SimpleNamespace(username=username, is_staff=is_staff))


class LoginTests(SimpleTestCase):
    def _user(self, vendedor, is_staff=False):
        return SimpleNamespace(id=1, username='u', is_staff=is_staff, vendedor=vendedor)

    def test_no_staff_sin_vendedor_falla(self):
        with self.assertRaises(AuthenticationFailed):
            TenantTokenSerializer.get_token(self._user(None))

    def test_no_staff_con_tenant_inactivo_falla(self):
        tenant = SimpleNamespace(slug='t', name='T', is_active=False)
        with self.assertRaises(AuthenticationFailed):
            TenantTokenSerializer.get_token(self._user(_vendedor(tenant)))

    def test_claims_cliente(self):
        tenant = SimpleNamespace(slug='t', name='T', is_active=True)
        token = TenantTokenSerializer.get_token(self._user(_vendedor(tenant)))
        self.assertEqual((token['role'], token['tenant_id'], token['tenant_name']), ('client', 't', 'T'))

    def test_staff_sin_vendedor_usa_default(self):
        token = TenantTokenSerializer.get_token(self._user(None, is_staff=True))
        self.assertEqual((token['role'], token['tenant_id']), ('admin', 'default'))


class PermissionTests(SimpleTestCase):
    def test_cliente_recibe_403_en_endpoints_admin(self):
        for view, kw in [(admin_clients.AdminClientListView, {}),
                         (admin_clients.AdminClientDetailView, {'slug': 'a'}),
                         (admin_clients.AdminClientPasswordView, {'slug': 'a'}),
                         (admin_clients.AdminClientTestChatView, {'slug': 'a'})]:
            self.assertEqual(_call(view, CLIENT, 'get', **kw).status_code, 403)


class CreateClientTests(SimpleTestCase):
    def test_crear_cliente(self):
        tenant = SimpleNamespace(slug='acme', name='Acme', is_active=True, agent_enabled=True,
                                 business_info='', system_prompt='', whatsapp_phone_number_id='',
                                 vendedores=MagicMock())
        tenant.vendedores.all.return_value = [_vendedor(tenant, 'acme_user')]
        with patch.object(clients_service, 'Tenant') as T, patch.object(clients_service, 'User') as U, \
                patch.object(clients_service, 'Vendedor') as V, patch.object(clients_service, 'transaction'), \
                patch.object(admin_clients, '_get_tenant', return_value=tenant):
            T.objects.filter.return_value.exists.return_value = False
            U.objects.filter.return_value.exists.return_value = False
            T.objects.create.return_value = tenant
            response = _call(admin_clients.AdminClientListView, STAFF, data={
                'name': 'Acme', 'slug': 'acme', 'username': 'acme_user',
                'password': 'Xk9#mQ2vLp7wZr', 'agent_enabled': True})
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.data['users'], ['acme_user'])
        V.objects.create.assert_called_once()

    def test_slug_duplicado_400(self):
        with patch.object(clients_service, 'Tenant') as T:
            T.objects.filter.return_value.exists.return_value = True
            response = _call(admin_clients.AdminClientListView, STAFF, data={
                'name': 'A', 'slug': 'a', 'username': 'u', 'password': 'Xk9#mQ2vLp7wZr'})
        self.assertEqual(response.status_code, 400)

    def test_password_debil_400(self):
        with patch.object(clients_service, 'Tenant') as T, patch.object(clients_service, 'User') as U:
            T.objects.filter.return_value.exists.return_value = False
            U.objects.filter.return_value.exists.return_value = False
            response = _call(admin_clients.AdminClientListView, STAFF, data={
                'name': 'A', 'slug': 'a', 'username': 'u', 'password': '123'})
        self.assertEqual(response.status_code, 400)


class ChangePasswordTests(SimpleTestCase):
    def test_actual_incorrecta_400(self):
        user = MagicMock(is_authenticated=True)
        user.check_password.return_value = False
        response = _call(account.ChangePasswordView, user,
                         data={'current_password': 'mala', 'new_password': 'Xk9#mQ2vLp7wZr'})
        self.assertEqual(response.status_code, 400)
        user.set_password.assert_not_called()

    def test_ok(self):
        user = MagicMock(is_authenticated=True)
        user.check_password.return_value = True
        response = _call(account.ChangePasswordView, user,
                         data={'current_password': 'x', 'new_password': 'Xk9#mQ2vLp7wZr'})
        self.assertEqual(response.status_code, 200)
        user.set_password.assert_called_once_with('Xk9#mQ2vLp7wZr')


class PhoneNumberIdTests(SimpleTestCase):
    def _patch(self, data, duplicado=False):
        tenant = MagicMock(slug='acme', created_at=MagicMock(), whatsapp_phone_number_id='')
        tenant.vendedores.all.return_value = []
        with patch.object(admin_clients, '_get_tenant', return_value=tenant), \
                patch.object(clients_service, 'Tenant') as T:
            T.objects.filter.return_value.exclude.return_value.exists.return_value = duplicado
            response = _call(admin_clients.AdminClientDetailView, STAFF, 'patch', data=data, slug='acme')
        return response, tenant

    def test_no_numerico_400(self):
        response, tenant = self._patch({'whatsapp_phone_number_id': '12ab'})
        self.assertEqual(response.status_code, 400)
        tenant.save.assert_not_called()

    def test_duplicado_400(self):
        response, _ = self._patch({'whatsapp_phone_number_id': '123'}, duplicado=True)
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.data['detail'], 'Ese número ya está asignado a otro cliente')

    def test_valido_se_guarda_y_se_devuelve(self):
        response, tenant = self._patch({'whatsapp_phone_number_id': '123456'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['whatsapp_phone_number_id'], '123456')
        tenant.save.assert_called_once_with(update_fields=['whatsapp_phone_number_id'])


def _tool_call(name, args):
    return SimpleNamespace(id='c1', function=SimpleNamespace(name=name, arguments=__import__('json').dumps(args)))


def _completion(content=None, tool_calls=None):
    return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=content, tool_calls=tool_calls))])


class TestChatTests(SimpleTestCase):
    def _tenant(self, prompt=''):
        return SimpleNamespace(slug='acme', agent_enabled=True, system_prompt=prompt, business_info='')

    def test_sin_efectos_y_con_traza(self):
        client = MagicMock()
        client.chat.completions.create.side_effect = [
            _completion(tool_calls=[_tool_call('registrar_lead', {'interes': 'ropa'}),
                                    _tool_call('derivar_a_humano', {})]),
            _completion('Listo'),
        ]
        with patch.object(admin_clients.Tenant, 'objects') as objs, \
                patch.object(groq_service, '_client', client), \
                patch.object(agent_tools, 'set_lead_data') as set_lead, \
                patch.object(agent_tools, 'get_contact_memory', return_value=None), \
                patch('chats.agenda.agenda_prompt', return_value=''), \
                patch('chats.services.control.pause_for_command') as pause:
            objs.filter.return_value.first.return_value = self._tenant()
            response = _call(admin_clients.AdminClientTestChatView, STAFF, slug='acme',
                             data={'history': [{'role': 'user', 'content': 'hola'}], 'message': 'quiero cotizar'})
        self.assertEqual(response.status_code, 200)
        set_lead.assert_not_called()
        pause.assert_not_called()
        self.assertEqual(response.data['mode'], 'agente')
        self.assertTrue(response.data['handoff'])
        self.assertEqual([t['name'] for t in response.data['tool_calls']], ['registrar_lead', 'derivar_a_humano'])
        self.assertEqual(response.data['reply'], 'Listo')

    def test_modo_real_sigue_el_camino_de_whatsapp_y_se_puede_borrar(self):
        view = admin_clients.AdminClientTestChatView
        with patch.object(admin_clients.Tenant, 'objects') as objs, \
                patch.object(admin_clients, 'run_bot') as dry, \
                patch.object(admin_clients, 'process_whatsapp_message', return_value={'reply': 'Hola'}) as real, \
                patch.object(admin_clients, 'resume_contact') as resume, \
                patch.object(admin_clients, 'reset_session', return_value=2) as reset, \
                patch.object(admin_clients.agenda, 'delete_for_contact', return_value=1) as citas:
            objs.filter.return_value.first.return_value = self._tenant()
            sent = _call(view, STAFF, slug='acme', data={'message': 'hola', 'real': True})
            deleted = _call(view, STAFF, 'delete', slug='acme')
        self.assertEqual(sent.data, {'reply': 'Hola'})
        dry.assert_not_called()
        slug, data = real.call_args.args
        self.assertEqual((slug, data['message']), ('acme', 'hola'))
        self.assertFalse(any(ch.isdigit() for ch in data['contact_phone']))  # no es un teléfono real
        session = f"acme_{data['contact_phone']}"
        reset.assert_called_once_with('acme', session)
        citas.assert_called_once_with('acme', session)
        resume.assert_any_call('acme', data['contact_phone'])
        self.assertEqual(deleted.data, {'appointments': 1, 'messages': 2})

    def test_validacion_y_groq_caido(self):
        with patch.object(admin_clients.Tenant, 'objects') as objs:
            objs.filter.return_value.first.return_value = self._tenant()
            bad = _call(admin_clients.AdminClientTestChatView, STAFF, slug='acme',
                        data={'history': [{'role': 'system', 'content': 'x'}], 'message': 'hola'})
            self.assertEqual(bad.status_code, 400)
            with patch.object(admin_clients, 'run_bot', side_effect=RuntimeError('boom')):
                down = _call(admin_clients.AdminClientTestChatView, STAFF, slug='acme', data={'message': 'hola'})
        self.assertEqual(down.status_code, 502)


class TenantPromptTests(SimpleTestCase):
    def _system(self, prompt):
        client = MagicMock()
        client.chat.completions.create.return_value = _completion('ok')
        with patch.object(groq_service, '_client', client):
            groq_service.run_bot('t', [], 'hola', tenant_config=(False, prompt, ''))
        return client.chat.completions.create.call_args.kwargs['messages'][0]['content']

    def test_usa_prompt_del_tenant(self):
        self.assertEqual(self._system('Eres un bot de pizzas'), 'Eres un bot de pizzas')

    def test_vacio_usa_prompt_base(self):
        self.assertEqual(self._system('  '), groq_service.SYSTEM_PROMPT)


class CreateClientCommandTests(SimpleTestCase):
    def test_escribe_archivo_y_no_imprime_la_contrasena(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / 'sub' / 'u.txt'
            out = StringIO()
            with patch('chats.management.commands.create_client.create_client_account') as create:
                call_command('create_client', slug='acme', name='Acme', username='u',
                             password_file=str(path), stdout=out)
            password = path.read_text().strip()
            self.assertGreaterEqual(len(password), 16)
            self.assertNotIn(password, out.getvalue())
            self.assertEqual(create.call_args.args[3], password)
            # si ya existe, falla sin tocar nada
            with self.assertRaises(CommandError):
                call_command('create_client', slug='acme', name='Acme', username='u',
                             password_file=str(path))
            self.assertEqual(path.read_text().strip(), password)


class TenantIdEnLlamadasTests(SimpleTestCase):
    def test_webhook_generico_pasa_tenant_id(self):
        from chats.views import webhook
        request = APIRequestFactory().post('/x/', {'session_id': 's', 'text_content': 'hola'}, format='json')
        force_authenticate(request, user=SimpleNamespace(is_authenticated=True),
                           token=SimpleNamespace(payload={'tenant_id': 'acme'}))
        result = {'response': 'ok', 'is_lead': False}
        with patch.object(webhook, 'create_interaction', return_value='i'), \
                patch.object(webhook, 'update_bot_response'), \
                patch.object(webhook, 'get_response', return_value=result) as gr:
            webhook.ChatWebhookView.as_view()(request)
        self.assertEqual(gr.call_args.kwargs['tenant_id'], 'acme')

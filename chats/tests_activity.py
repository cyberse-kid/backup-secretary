from datetime import datetime
from types import SimpleNamespace
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import SimpleTestCase
from rest_framework.test import APIRequestFactory, force_authenticate

from chats import agent_tools, repository
from chats.views import agent

STAFF = User(username='nicolas', is_staff=True)
CLIENT = User(username='cliente1', is_staff=False)


def _get(view, user, query='', **kwargs):
    request = APIRequestFactory().get('/x/' + query)
    force_authenticate(request, user=user, token=SimpleNamespace(payload={'tenant_id': 't1'}))
    return view.as_view()(request, **kwargs)


class AgentActionsTests(SimpleTestCase):
    def test_cada_herramienta_tiene_un_tipo_valido(self):
        self.assertEqual(set(agent_tools.TOOL_KINDS), set(agent_tools.EXECUTORS))
        self.assertLessEqual(set(agent_tools.TOOL_KINDS.values()), set(agent_tools.ACTION_KINDS))

    def test_guarda_solo_las_acciones_exitosas(self):
        actions = agent_tools.agent_actions([
            {'name': 'solicitar_llamada', 'arguments': {'motivo': 'precio'}, 'result': {'ok': True}},
            {'name': 'registrar_lead', 'arguments': {}, 'result': {'error': 'interes es requerido'}},
            {'name': 'inventada', 'arguments': None, 'result': {'error': 'x'}},
        ])
        self.assertEqual(actions, [{'kind': 'llamada', 'arguments': '{"motivo": "precio"}'}])
        self.assertEqual(agent_tools.agent_actions(None), [])

    def test_doc_nuevo_no_duplica_y_doc_antiguo_usa_marcas(self):
        nuevo = {'wants_call': True, 'agent_actions': [{'kind': 'llamada', 'arguments': '{"motivo": "x"}'}]}
        self.assertEqual(repository._doc_actions(nuevo), [{'kind': 'llamada', 'arguments': {'motivo': 'x'}}])
        antiguo = {'wants_call': True, 'handoff': True, 'lead_data': {'rubro': 'café'}}
        self.assertEqual(repository._doc_actions(antiguo), [
            {'kind': 'lead', 'arguments': {'rubro': 'café'}},
            {'kind': 'llamada', 'arguments': {}}, {'kind': 'derivacion', 'arguments': {}}])


class AgentActivityViewTests(SimpleTestCase):
    def test_consulta_solo_el_tenant_del_token(self):
        queries = []

        class Cursor(list):
            def sort(self, *a): return self
            def limit(self, n): return self

        doc = {'_id': 'a', 'created_at': datetime(2026, 12, 22), 'bot_response': 'ok', 'wants_call': True}
        collection = SimpleNamespace(
            aggregate=lambda p: queries.append(p[0]['$match']) or [{'llamada': [{'n': 2}], 'cita': []}],
            find=lambda q: queries.append(q) or Cursor([doc]))
        with patch('chats.repository.col', return_value=collection):
            r = _get(agent.AgentActivityView, CLIENT, '?kind=llamada&tenant_id=otro')
        self.assertEqual(r.status_code, 200)
        self.assertEqual([q['tenant_id'] for q in queries], ['t1', 't1'])
        self.assertEqual((r.data['counts']['llamada'], r.data['counts']['cita']), (2, 0))
        self.assertEqual(r.data['results'][0]['reply'], 'ok')

    def test_parametros_invalidos(self):
        for query in ('?days=0', '?days=x', '?days=91', '?kind=otro'):
            self.assertEqual(_get(agent.AgentActivityView, CLIENT, query).status_code, 400, query)

    def test_panel_de_otro_cliente_solo_staff(self):
        self.assertEqual(_get(agent.AdminClientAgentView, CLIENT, slug='t2').status_code, 403)
        with patch.object(agent, 'Tenant') as tenant, \
                patch.object(agent, 'agent_activity', return_value={}) as activity:
            self.assertEqual(_get(agent.AdminClientAgentView, STAFF, slug='t2').status_code, 200)
            activity.assert_called_once_with('t2', 30, 'mensaje')
            tenant.objects.filter.return_value.exists.return_value = False
            self.assertEqual(_get(agent.AdminClientAgentView, STAFF, slug='nada').status_code, 404)

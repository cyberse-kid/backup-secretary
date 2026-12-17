from datetime import date
from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase
from rest_framework.test import APIRequestFactory, force_authenticate

from chats.repository import build_dashboard, update_bot_response
from chats.views import dashboard as dashboard_view


class BuildDashboardTests(SimpleTestCase):
    def test_rellena_dias_en_cero_y_cinco_estados(self):
        raw = {
            'messages': [{'n': 5}], 'conversations': [{'n': 4}], 'leads': [{'n': 1}],
            'daily_messages': [{'_id': '2026-01-02', 'n': 5}],
            'daily_leads': [{'_id': '2026-01-02', 'n': 1}],
            'lead_status': [{'_id': 'contacted', 'n': 1}],
        }
        data = build_dashboard(3, date(2026, 1, 1), raw, 2)
        self.assertEqual(data['daily'], [
            {'date': '2026-01-01', 'messages': 0, 'leads': 0},
            {'date': '2026-01-02', 'messages': 5, 'leads': 1},
            {'date': '2026-01-03', 'messages': 0, 'leads': 0},
        ])
        self.assertEqual(data['leads_by_status'], {
            'lead_captured': 0, 'contacted': 1, 'in_progress': 0, 'closed': 0, 'lost': 0,
        })
        self.assertEqual(data['totals']['conversion_rate'], 0.25)
        self.assertEqual(data['totals']['paused_now'], 2)

    def test_conversion_cero_sin_conversaciones(self):
        data = build_dashboard(1, date(2026, 1, 1), {}, 0)
        self.assertEqual(data['totals']['conversion_rate'], 0)
        self.assertEqual(data['totals']['messages'], 0)


class DashboardViewTests(SimpleTestCase):
    def _get(self, query=''):
        request = APIRequestFactory().get('/api/dashboard/' + query)
        force_authenticate(
            request,
            user=SimpleNamespace(is_authenticated=True),
            token=SimpleNamespace(payload={'tenant_id': 'default'}),
        )
        return dashboard_view.DashboardView.as_view()(request)

    def test_contrato_con_days_por_defecto(self):
        stats = build_dashboard(30, date(2026, 1, 1), {}, 0)
        with patch.object(dashboard_view, 'dashboard_stats', return_value=stats) as m, \
                patch.object(dashboard_view, '_agent_enabled', return_value=True):
            response = self._get()
        m.assert_called_once_with('default', 30)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(set(response.data), {'days', 'plan', 'totals', 'leads_by_status', 'daily'})
        self.assertEqual(response.data['plan'], 'agente')
        self.assertEqual(len(response.data['daily']), 30)

    def test_days_invalido_devuelve_400(self):
        for q in ('?days=0', '?days=91', '?days=abc'):
            self.assertEqual(self._get(q).status_code, 400)


class HandoffPersistTests(SimpleTestCase):
    def test_update_bot_response_guarda_handoff(self):
        updates = []
        collection = SimpleNamespace(update_one=lambda q, u: updates.append(u))
        with patch('chats.repository.col', return_value=collection):
            update_bot_response('i1', 'ok', handoff=True)
            update_bot_response('i2', 'ok')
        self.assertTrue(updates[0]['$set']['handoff'])
        self.assertFalse(updates[1]['$set']['handoff'])

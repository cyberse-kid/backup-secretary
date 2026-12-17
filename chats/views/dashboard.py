from rest_framework.views import APIView
from rest_framework.response import Response
from ..groq_service import _agent_enabled
from ..repository import dashboard_stats
from .base import TenantMixin


class DashboardView(TenantMixin, APIView):
    """
    GET /api/dashboard/?days=30
    Métricas del tenant para el dashboard de la web y la app Android.
    days: entero 1..90 (por defecto 30); inválido → 400.
    """
    def get(self, request):
        raw_days = request.query_params.get('days', '30')
        try:
            days = int(raw_days)
        except (TypeError, ValueError):
            days = 0
        if not 1 <= days <= 90:
            return Response({'error': 'days debe ser un entero entre 1 y 90'}, status=400)

        tenant_id = self.get_tenant_id()
        data = dashboard_stats(tenant_id, days)
        return Response({
            'days': data['days'],
            'plan': 'agente' if _agent_enabled(tenant_id) else 'basico',
            'totals': data['totals'],
            'leads_by_status': data['leads_by_status'],
            'daily': data['daily'],
        })

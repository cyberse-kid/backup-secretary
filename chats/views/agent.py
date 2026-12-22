from rest_framework.response import Response
from rest_framework.views import APIView

from core.permissions import IsStaffUser
from ..models import Tenant
from ..repository import AGENT_FILTERS, agent_activity
from .base import TenantMixin
from .dashboard import parse_days


def _activity_response(request, tenant_id):
    days = parse_days(request)
    kind = request.query_params.get('kind', 'mensaje')
    if days is None or kind not in AGENT_FILTERS:
        return Response(
            {'detail': f'days debe ser 1 a 90 y kind uno de {list(AGENT_FILTERS)}'}, status=400)
    return Response(agent_activity(tenant_id, days, kind))


class AgentActivityView(TenantMixin, APIView):
    """
    GET /api/agent/activity/?days=30&kind=llamada
    Panel del agente del propio cliente (web y app Android).
    """
    def get(self, request):
        return _activity_response(request, self.get_tenant_id())


class AdminClientAgentView(APIView):
    """GET /api/admin/clients/<slug>/agent/: el mismo panel para el cliente elegido (solo staff)."""
    permission_classes = [IsStaffUser]

    def get(self, request, slug):
        if not Tenant.objects.filter(slug=slug).exists():
            return Response({'detail': 'Cliente no encontrado'}, status=404)
        return _activity_response(request, slug)

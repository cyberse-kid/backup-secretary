from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework.parsers import JSONParser
from ..repository import (
    list_leads,
    get_interaction,
)
from .base import TenantMixin

# ÔöÇÔöÇ Leads ÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇ

class LeadListView(TenantMixin, APIView):
    """
    GET /api/leads/
    Lista paginada de leads del tenant. La app Android consulta esto.
    Query params: ?platform=whatsapp&page=1
    """
    def get(self, request):
        tenant_id = self.get_tenant_id()
        platform  = request.query_params.get('platform')
        page      = int(request.query_params.get('page', 1))

        leads = list_leads(tenant_id, platform=platform, page=page)
        for lead in leads:
            lead['created_at'] = lead['created_at'].isoformat()
            lead['updated_at'] = lead['updated_at'].isoformat()

        return Response({'results': leads, 'page': page})

class LeadDetailView(TenantMixin, APIView):
    """
    GET /api/leads/<interaction_id>/
    Detalle completo de un lead. La app Android lo usa al tocar un lead.
    """
    def get(self, request, interaction_id):
        tenant_id   = self.get_tenant_id()
        interaction = get_interaction(interaction_id)

        if not interaction:
            return Response({'error': 'No encontrado'}, status=404)

        if interaction.get('tenant_id') != tenant_id:
            return Response({'error': 'Sin acceso'}, status=403)

        interaction['_id']        = str(interaction['_id'])
        interaction['created_at'] = interaction['created_at'].isoformat()
        interaction['updated_at'] = interaction['updated_at'].isoformat()

        return Response(interaction)

class LeadStatusView(TenantMixin, APIView):
    """
    PUT /api/leads/<interaction_id>/status/
    La app Android actualiza el estado de un lead.
    Estados v├ílidos: lead_captured ÔåÆ contacted ÔåÆ in_progress ÔåÆ closed | lost
    """
    parser_classes = [JSONParser]

    def put(self, request, interaction_id):
        from core.mongo import col
        from datetime import datetime, timezone

        tenant_id  = self.get_tenant_id()
        new_status = request.data.get('status', '').strip()

        VALID = ['lead_captured', 'contacted', 'in_progress', 'closed', 'lost']
        if new_status not in VALID:
            return Response(
                {'error': f'Status inv├ílido. Opciones: {VALID}'},
                status=400
            )

        result = col('chat_interactions').update_one(
            {'_id': interaction_id, 'tenant_id': tenant_id},
            {'$set': {
                'status':     new_status,
                'updated_at': datetime.now(timezone.utc),
            }}
        )

        if result.matched_count == 0:
            return Response({'error': 'Lead no encontrado'}, status=404)

        return Response({
            'status':         new_status,
            'interaction_id': interaction_id,
        })

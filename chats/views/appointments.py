from datetime import date, datetime, timedelta

from rest_framework.exceptions import NotFound
from rest_framework.parsers import JSONParser
from rest_framework.response import Response
from rest_framework.views import APIView

from core.permissions import IsStaffUser
from .. import agenda
from ..models import Tenant
from .base import TenantMixin

MAX_RANGE_DAYS = 92
CONFLICT = {'detail': 'Esa hora ya está ocupada'}


def _list_response(request, tenant_id):
    try:
        first = date.fromisoformat(request.query_params.get('from', ''))
        last = date.fromisoformat(request.query_params.get('to', ''))
    except ValueError:
        return Response({'detail': 'from y to deben ser fechas AAAA-MM-DD'}, status=400)
    if not timedelta(0) <= last - first < timedelta(days=MAX_RANGE_DAYS):
        return Response({'detail': f'El rango debe ser de 1 a {MAX_RANGE_DAYS} días'}, status=400)
    return Response({'results': agenda.list_appointments(tenant_id, first, last)})


def _starts_at(value) -> datetime:
    """Fecha ISO futura; sin zona se toma como hora de Chile. Lanza ValueError."""
    try:
        starts_at = datetime.fromisoformat(str(value))
    except ValueError:
        raise ValueError('starts_at debe ser una fecha y hora ISO') from None
    if starts_at.tzinfo is None:
        starts_at = starts_at.replace(tzinfo=agenda.TZ)
    if starts_at <= datetime.now(agenda.TZ):
        raise ValueError('Esa hora ya pasó')
    return starts_at


def _text(data, key, limit):
    return str(data.get(key) or '').strip()[:limit]


class AppointmentListView(TenantMixin, APIView):
    """
    GET  /api/appointments/?from=2026-12-01&to=2026-12-31  Citas del cliente en ese rango.
    POST /api/appointments/  Cita creada a mano: {starts_at, kind, contact_name, contact_phone?, reason?}
    """
    parser_classes = [JSONParser]

    def get(self, request):
        return _list_response(request, self.get_tenant_id())

    def post(self, request):
        data = request.data if isinstance(request.data, dict) else {}
        kind, name = data.get('kind'), _text(data, 'contact_name', 100)
        try:
            starts_at = _starts_at(data.get('starts_at'))
            if kind not in agenda.KINDS:
                raise ValueError(f'kind debe ser uno de {list(agenda.KINDS)}')
            if not name:
                raise ValueError('contact_name es obligatorio')
            doc = agenda.create_appointment(
                self.get_tenant_id(), starts_at, kind, contact_name=name,
                contact_phone=_text(data, 'contact_phone', 30), reason=_text(data, 'reason', 300))
        except ValueError as e:
            return Response({'detail': str(e)}, status=400)
        except agenda.AgendaConflict:
            return Response(CONFLICT, status=409)
        return Response(agenda.serialize(doc), status=201)


class AppointmentDetailView(TenantMixin, APIView):
    """PATCH /api/appointments/<id>/  Mueve la cita o cambia su estado o motivo."""
    parser_classes = [JSONParser]

    def patch(self, request, appointment_id):
        data = request.data if isinstance(request.data, dict) else {}
        changes = {}
        try:
            if 'starts_at' in data:
                changes['starts_at'] = _starts_at(data['starts_at'])
            if 'status' in data:
                if data['status'] not in agenda.STATUSES:
                    raise ValueError(f'status debe ser uno de {list(agenda.STATUSES)}')
                changes['status'] = data['status']
            if 'reason' in data:
                changes['reason'] = _text(data, 'reason', 300)
            if not changes:
                raise ValueError('Envía starts_at, status o reason')
            doc = agenda.update_appointment(self.get_tenant_id(), appointment_id, changes)
        except ValueError as e:
            return Response({'detail': str(e)}, status=400)
        except agenda.AgendaConflict:
            return Response(CONFLICT, status=409)
        if doc is None:
            return Response({'detail': 'Cita no encontrada'}, status=404)
        return Response(agenda.serialize(doc))


class AgendaSettingsView(TenantMixin, APIView):
    """GET y PUT /api/appointments/settings/  Horario de atención e interruptor de la agenda."""
    parser_classes = [JSONParser]

    def get(self, request, **kwargs):
        return Response(agenda.get_settings(self.get_tenant_id()))

    def put(self, request, **kwargs):
        try:
            return Response(agenda.save_settings(self.get_tenant_id(), request.data))
        except ValueError as e:
            return Response({'detail': str(e)}, status=400)


class AdminClientAgendaSettingsView(AgendaSettingsView):
    """GET y PUT /api/admin/clients/<slug>/appointments/settings/  El horario de un cliente (solo staff)."""
    permission_classes = [IsStaffUser]

    def get_tenant_id(self):
        if not Tenant.objects.filter(slug=self.kwargs['slug']).exists():
            raise NotFound('Cliente no encontrado')
        return self.kwargs['slug']


class AdminClientAppointmentsView(APIView):
    """GET /api/admin/clients/<slug>/appointments/?from=&to=  (solo staff)"""
    permission_classes = [IsStaffUser]

    def get(self, request, slug):
        if not Tenant.objects.filter(slug=slug).exists():
            return Response({'detail': 'Cliente no encontrado'}, status=404)
        return _list_response(request, slug)

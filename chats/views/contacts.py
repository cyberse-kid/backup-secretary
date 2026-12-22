from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework.parsers import JSONParser
from ..repository import (
    pause_contact,
    resume_contact,
    list_tenant_contacts,
    list_session_messages,
    reset_context,
)
from ..services.control import (
    _display_phone,
    _contact_keys,
)
from .base import TenantMixin

# ── Contactos (control del bot por contacto) ─────────────────────────────────

class ContactListView(TenantMixin, APIView):
    """
    GET /api/contacts/
    Contactos del tenant (uno por conversación, contactos más recientes
    primero) con el estado del bot: paused + last_activity, message_count.
    La app Android usa esto para la sección de Contactos.
    """
    def get(self, request):
        tenant_id = self.get_tenant_id()
        contacts = list_tenant_contacts(tenant_id)
        for contact in contacts:
            for field in ('last_activity', 'paused_until'):
                value = contact.get(field)
                contact[field] = value.isoformat() if hasattr(value, 'isoformat') else None
        return Response({'results': contacts})

class ContactMessagesView(TenantMixin, APIView):
    """
    GET /api/contacts/messages/?session_id=...
    Últimos 200 mensajes de un contacto con la respuesta del bot a cada uno.
    """
    def get(self, request):
        session_id = request.query_params.get('session_id', '')
        if not session_id:
            return Response({'detail': 'session_id es obligatorio'}, status=400)
        messages = list_session_messages(self.get_tenant_id(), session_id)
        for message in messages:
            message['_id'] = str(message['_id'])
            message['created_at'] = message['created_at'].isoformat()
        return Response({'results': messages})

class ContactResetView(TenantMixin, APIView):
    """
    POST /api/contacts/reset/
    El bot empieza de cero con el contacto; los mensajes y el lead se conservan.
    Body: { "session_id": "..." }
    """
    parser_classes = [JSONParser]

    def post(self, request):
        session_id = str(request.data.get('session_id') or '')
        if not session_id:
            return Response({'detail': 'session_id es obligatorio'}, status=400)
        if not reset_context(self.get_tenant_id(), session_id):
            return Response({'detail': 'Contacto no encontrado'}, status=404)
        return Response({'reset': True})

class ContactPauseView(TenantMixin, APIView):
    """
    POST /api/contacts/pause/
    Pausa el bot para un contacto (el negocio responde manualmente).
    Body: { "contact_phone": "...", "contact_name": "...", "minutes": 60 }
    Con `minutes` (opcional, 1 a 1440) la pausa vence sola.
    Se pausan todas las claves del contacto (teléfono, y el nombre si la app
    lo usa como identificador), igual que hace el comando #stop.
    """
    parser_classes = [JSONParser]

    def post(self, request):
        tenant_id = self.get_tenant_id()
        contact_phone = str(request.data.get('contact_phone') or '').strip()
        contact_name  = str(request.data.get('contact_name') or '').strip()

        if not contact_phone and not contact_name:
            return Response(
                {'error': 'contact_phone o contact_name es obligatorio'},
                status=400,
            )

        minutes = request.data.get('minutes')
        if minutes is not None and (type(minutes) is not int or not 1 <= minutes <= 1440):
            return Response({'detail': 'minutes debe ser un entero de 1 a 1440'}, status=400)

        keys = _contact_keys(contact_phone, contact_name)
        display = _display_phone(contact_phone) or contact_name
        for key in keys:
            if key:
                pause_contact(tenant_id, key, display, minutes=minutes)

        return Response({
            'paused':        True,
            'contact_phone': display,
            'contact_name':  contact_name,
        })

class ContactResumeView(TenantMixin, APIView):
    """
    POST /api/contacts/resume/
    Reactiva el bot para un contacto (equivale al comando #start).
    Body: { "contact_phone": "...", "contact_name": "..." }
    """
    parser_classes = [JSONParser]

    def post(self, request):
        tenant_id = self.get_tenant_id()
        contact_phone = str(request.data.get('contact_phone') or '').strip()
        contact_name  = str(request.data.get('contact_name') or '').strip()

        if not contact_phone and not contact_name:
            return Response(
                {'error': 'contact_phone o contact_name es obligatorio'},
                status=400,
            )

        keys = _contact_keys(contact_phone, contact_name)
        for key in keys:
            if key:
                resume_contact(tenant_id, key)

        return Response({
            'paused':        False,
            'contact_phone': _display_phone(contact_phone) or contact_name,
            'contact_name':  contact_name,
        })

from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework.parsers import JSONParser
from ..repository import (
    pause_contact,
    resume_contact,
    list_tenant_contacts,
)
from ..services.control import (
    _display_phone,
    _contact_keys,
)
from .base import TenantMixin

# ÔöÇÔöÇ Contactos (control del bot por contacto) ÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇ

class ContactListView(TenantMixin, APIView):
    """
    GET /api/contacts/
    Contactos del tenant (uno por conversaci├│n, contactos m├ís recientes
    primero) con el estado del bot: paused + last_activity, message_count.
    La app Android usa esto para la secci├│n de Contactos.
    """
    def get(self, request):
        tenant_id = self.get_tenant_id()
        contacts = list_tenant_contacts(tenant_id)
        for contact in contacts:
            activity = contact.get('last_activity')
            contact['last_activity'] = (
                activity.isoformat() if hasattr(activity, 'isoformat') else None
            )
        return Response({'results': contacts})

class ContactPauseView(TenantMixin, APIView):
    """
    POST /api/contacts/pause/
    Pausa el bot para un contacto (el negocio responde manualmente).
    Body: { "contact_phone": "...", "contact_name": "..." }
    Se pausan todas las claves del contacto (tel├®fono, y el nombre si la app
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

        keys = _contact_keys(contact_phone, contact_name)
        display = _display_phone(contact_phone) or contact_name
        for key in keys:
            if key:
                pause_contact(tenant_id, key, display)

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

import logging
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework.parsers import JSONParser
from ..repository import (
    reset_session,
    reset_tenant,
)
from ..services.control import (
    _reset_password_configured,
    _reset_password_ok,
    _truthy,
)
from .base import TenantMixin

logger = logging.getLogger(__name__)

# ÔöÇÔöÇ Reinicio de chat por API (solo testing) ÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇ

class ResetChatView(TenantMixin, APIView):
    """
    POST /api/whatsapp/reset/
    Borra el historial de un chat (o de todos los chats del tenant).

    Body JSON:
      {
        "password": "clave-configurada-en-CHAT_RESET_PASSWORD",
        "contact_phone": "+56911111111",   # para borrar una sola conversaci├│n
        "all": true                        # o true para borrar todo el tenant
      }
    """
    parser_classes = [JSONParser]

    def post(self, request):
        if not _reset_password_configured():
            return Response(
                {'error': 'El reinicio de chat est├í deshabilitado.'},
                status=403,
            )

        password = str(request.data.get('password') or '')
        if not _reset_password_ok(password):
            return Response({'error': 'Contrase├▒a incorrecta.'}, status=403)

        tenant_id = self.get_tenant_id()
        delete_all = _truthy(request.data.get('all', False))

        if delete_all:
            deleted = reset_tenant(tenant_id)
            logger.info(
                "Reset de tenant por API: tenant=%s borrados=%s",
                tenant_id, deleted,
            )
            return Response({
                'reset':    True,
                'scope':    'tenant',
                'deleted':  deleted,
            })

        contact_phone = str(request.data.get('contact_phone', '')).strip()
        if not contact_phone:
            return Response(
                {'error': 'contact_phone requerido (o usa "all": true).'},
                status=400,
            )

        session_id = f"{tenant_id}_{contact_phone}"
        deleted = reset_session(tenant_id, session_id)
        logger.info(
            "Reset de sesi├│n por API: sesi├│n=%s borrados=%s",
            session_id, deleted,
        )
        return Response({
            'reset':      True,
            'scope':      'session',
            'session_id': session_id,
            'deleted':    deleted,
        })

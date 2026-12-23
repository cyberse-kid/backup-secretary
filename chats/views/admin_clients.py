# chats/views/admin_clients.py
# Administración de clientes (solo staff): alta, prompts, contraseñas y chat
# de prueba (sin efectos, o real con un contacto de prueba).
import logging

from rest_framework.parsers import JSONParser
from rest_framework.response import Response
from rest_framework.views import APIView

from core.permissions import IsStaffUser
from .. import agenda
from ..agent_tools import DRY_EXECUTORS
from ..groq_service import SYSTEM_PROMPT, run_bot
from ..models import Tenant, Vendedor
from ..repository import reset_session, resume_contact
from ..services.clients import create_client_account, password_error, phone_number_id_error
from ..services.control import _contact_keys
from .webhook import process_whatsapp_message

logger = logging.getLogger(__name__)

MAX_HISTORY = 30
MAX_MESSAGE = 2000
MAX_HISTORY_CONTENT = 4000
# Sin dígitos a propósito: así ningún recordatorio sale por WhatsApp a un número real.
TEST_PHONE = 'chat-de-prueba'
TEST_NAME = '🧪 Prueba'


def _usernames(tenant):
    return sorted(v.user.username for v in tenant.vendedores.all())


def _summary(t):
    return {
        'slug': t.slug, 'name': t.name, 'is_active': t.is_active,
        'agent_enabled': t.agent_enabled, 'users': _usernames(t),
        'whatsapp_phone_number_id': t.whatsapp_phone_number_id,
        'created_at': t.created_at.isoformat(),
    }


def _detail(t):
    return {
        'slug': t.slug, 'name': t.name, 'is_active': t.is_active,
        'agent_enabled': t.agent_enabled, 'business_info': t.business_info,
        'system_prompt': t.system_prompt, 'default_prompt': SYSTEM_PROMPT,
        'whatsapp_phone_number_id': t.whatsapp_phone_number_id,
        'users': _usernames(t),
    }


def _not_found():
    return Response({'detail': 'Cliente no encontrado'}, status=404)


def _get_tenant(slug):
    return Tenant.objects.prefetch_related('vendedores__user').filter(slug=slug).first()


class _StaffView(APIView):
    permission_classes = [IsStaffUser]
    parser_classes = [JSONParser]


class AdminClientListView(_StaffView):
    """GET lista clientes; POST crea Tenant + usuario + Vendedor."""

    def get(self, request):
        tenants = Tenant.objects.prefetch_related('vendedores__user').order_by('name')
        return Response({'results': [_summary(t) for t in tenants]})

    def post(self, request):
        d = request.data
        try:
            tenant = create_client_account(
                d.get('name'), d.get('slug'), d.get('username'), d.get('password'),
                agent_enabled=d.get('agent_enabled') is True,
                business_info=d.get('business_info') or '',
                system_prompt=d.get('system_prompt') or '',
                whatsapp_phone_number_id=d.get('whatsapp_phone_number_id') or '',
            )
        except ValueError as e:
            return Response({'detail': str(e)}, status=400)
        return Response(_detail(_get_tenant(tenant.slug)), status=201)


# campo -> tipo esperado
_EDITABLE = {'name': str, 'is_active': bool, 'agent_enabled': bool,
             'business_info': str, 'system_prompt': str, 'whatsapp_phone_number_id': str}


class AdminClientDetailView(_StaffView):
    def get(self, request, slug):
        tenant = _get_tenant(slug)
        return Response(_detail(tenant)) if tenant else _not_found()

    def patch(self, request, slug):
        tenant = _get_tenant(slug)
        if not tenant:
            return _not_found()
        changes = {}
        for field, typ in _EDITABLE.items():
            if field in request.data:
                value = request.data[field]
                if not isinstance(value, typ) or (field == 'name' and not value.strip()):
                    return Response({'detail': f'{field} inválido'}, status=400)
                if field == 'whatsapp_phone_number_id':
                    value = value.strip()
                    error = phone_number_id_error(value, exclude_slug=slug)
                    if error:
                        return Response({'detail': error}, status=400)
                changes[field] = value.strip() if field == 'name' else value
        for field, value in changes.items():
            setattr(tenant, field, value)
        if changes:
            tenant.save(update_fields=list(changes))
        return Response(_detail(tenant))


class AdminClientPasswordView(_StaffView):
    """POST: el admin cambia la contraseña de un usuario del cliente."""

    def post(self, request, slug):
        tenant = _get_tenant(slug)
        if not tenant:
            return _not_found()
        new = request.data.get('new_password')
        if not isinstance(new, str) or not new:
            return Response({'detail': 'new_password es requerido'}, status=400)

        vendedores = list(tenant.vendedores.all())
        username = request.data.get('username')
        if username:
            vendedor = next((v for v in vendedores if v.user.username == username), None)
            if vendedor is None:
                return Response({'detail': 'El usuario no pertenece a este cliente'}, status=400)
        elif len(vendedores) == 1:
            vendedor = vendedores[0]
        else:
            return Response({'detail': 'Indica username: el cliente no tiene exactamente un usuario'}, status=400)

        error = password_error(new, vendedor.user)
        if error:
            return Response({'detail': error}, status=400)
        vendedor.user.set_password(new)
        vendedor.user.save(update_fields=['password'])
        return Response({'detail': 'Contraseña actualizada'})


def _parse_history(raw):
    """Valida el historial del chat de prueba; devuelve (lista, error)."""
    if not isinstance(raw, list) or len(raw) > MAX_HISTORY:
        return None, f'history debe ser una lista de máximo {MAX_HISTORY} mensajes'
    history = []
    for m in raw:
        if (not isinstance(m, dict) or m.get('role') not in ('user', 'assistant')
                or not isinstance(m.get('content'), str)
                or len(m['content']) > MAX_HISTORY_CONTENT):
            return None, 'history: cada mensaje necesita role user|assistant y content de texto'
        history.append({'role': m['role'], 'content': m['content']})
    return history, None


class AdminClientTestChatView(_StaffView):
    """
    POST: conversa con el bot del cliente sin guardar ni pausar nada. Con `real: true` sigue el
    mismo camino que un WhatsApp entrante (guarda, agenda y avisa) con un contacto de prueba.
    DELETE: borra todo lo que dejó ese contacto de prueba.
    """

    def delete(self, request, slug):
        if not Tenant.objects.filter(slug=slug).exists():
            return _not_found()
        session_id = f'{slug}_{TEST_PHONE}'
        for key in _contact_keys(TEST_PHONE, TEST_NAME):
            resume_contact(slug, key)
        return Response({'appointments': agenda.delete_for_contact(slug, session_id),
                         'messages': reset_session(slug, session_id)})

    def post(self, request, slug):
        tenant = Tenant.objects.filter(slug=slug).first()
        if not tenant:
            return _not_found()
        history, error = _parse_history(request.data.get('history', []))
        message = request.data.get('message')
        if not error and (not isinstance(message, str) or not message.strip()
                          or len(message) > MAX_MESSAGE):
            error = f'message es requerido (máx. {MAX_MESSAGE} caracteres)'
        if error:
            return Response({'detail': error}, status=400)

        if request.data.get('real') is True:
            try:
                return Response(process_whatsapp_message(slug, {
                    'contact_phone': TEST_PHONE, 'contact_name': TEST_NAME, 'message': message}))
            except Exception:
                logger.exception('Fallo el chat de prueba real')
                return Response({'detail': 'El bot no respondió, intenta de nuevo'}, status=502)

        context = {'tenant_id': slug, 'contact_phone': '+56900000000',
                   'contact_name': 'Prueba', 'interaction_id': 'test',
                   'session_id': f'{slug}_test'}
        try:
            r = run_bot(slug, history, message.strip(), context, DRY_EXECUTORS,
                        tenant_config=(tenant.agent_enabled, tenant.system_prompt,
                                      tenant.business_info))
        except Exception as e:
            logger.warning("Fallo el chat de prueba: %s", e)
            return Response({'detail': 'El modelo no respondió, intenta de nuevo'}, status=502)
        return Response({
            'reply': r['response'], 'mode': r['mode'],
            'is_lead': r['is_lead'], 'wants_call': r['wants_call'],
            'interview_complete': r['interview_complete'], 'handoff': r['handoff'],
            'tool_calls': r['tool_calls'],
        })

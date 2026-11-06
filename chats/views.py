# chats/views.py
import os
import re
import hmac
import time
import hashlib
import tempfile
import traceback
import logging
from django.conf import settings

from pymongo.errors import DuplicateKeyError

logger = logging.getLogger(__name__)

from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework.parsers import MultiPartParser, JSONParser
from rest_framework.permissions import AllowAny

from .repository import (
    create_interaction,
    update_bot_response,
    list_leads,
    get_interaction,
    find_by_message_id,
    find_recent_by_text,
    find_last_bot_response,
    find_recent_bot_response,
    reset_session,
    reset_tenant,
    list_session_ids,
    reset_sessions,
    pause_contact,
    resume_contact,
    is_contact_paused,
    list_paused_contacts,
    list_tenant_contacts,
    remember_outgoing,
    is_recent_outgoing,
)
from .groq_service import get_response
from .audio_service import transcribe


# ── Utilidades anti-eco / anti-duplicados ────────────────────────────────────

_OUTGOING_FLAGS = (
    'from_me', 'fromMe', 'is_outgoing', 'outgoing', 'sent_by_business',
)


def _normalize(text: str) -> str:
    """Normaliza espacios y mayúsculas para comparar mensajes."""
    return ' '.join((text or '').split()).strip().casefold()


def _is_outgoing(data) -> bool:
    """La app puede avisar que el mensaje lo envió el propio negocio."""
    for key in _OUTGOING_FLAGS:
        value = data.get(key)
        if value is True:
            return True
        if str(value).strip().lower() in ('true', '1', 'yes', 'si', 'sí'):
            return True
    return False


def _ignored_payload(reason: str, interaction_id: str = '') -> dict:
    payload = {
        'reply':              '',
        'is_lead':            False,
        'wants_call':         False,
        'interview_complete': False,
        'ignored':            True,
        'reason':             reason,
    }
    if interaction_id:
        payload['interaction_id'] = interaction_id
    return payload


def _duplicate_payload(doc: dict) -> dict:
    payload = _ignored_payload('duplicate', str(doc.get('_id', '')))
    payload.update({
        'duplicate':   True,
        'previous_reply': doc.get('bot_response', ''),
        'is_lead':     bool(doc.get('is_lead')),
        'wants_call':  bool(doc.get('wants_call')),
        'interview_complete': bool(doc.get('interview_complete')),
    })
    return payload


def _dedupe_id(tenant_id: str, session_id: str, message: str) -> str:
    """
    ID determinista por mensaje + ventana corta. Si la app manda el mismo
    mensaje dos veces casi al mismo tiempo (incluso en workers distintos),
    el segundo insert choca contra el _id y se descarta.
    """
    bucket_seconds = max(
        5, getattr(settings, 'WHATSAPP_DEDUPE_BUCKET_SECONDS', 10)
    )
    bucket = int(time.time() // bucket_seconds)
    seed = f'{tenant_id}|{session_id}|{_normalize(message)}|{bucket}'
    return hashlib.sha256(seed.encode('utf-8')).hexdigest()


# ── Reinicio de chat con contraseña (solo para testing) ─────────────────────

_RESET_COMMAND_RE = re.compile(
    r'^\s*(?:[#/!.]\s*reset|reiniciar\s+(?:el\s+)?chat)\b\s*(?P<password>.*)$',
    re.IGNORECASE | re.DOTALL,
)


def _parse_reset_command(message: str):
    """
    Devuelve los argumentos del comando si el mensaje es un reinicio.
    Devuelve None si es un mensaje normal.

    Formatos aceptados:
      #reset <contraseña>                  (chat actual)
      #reset <teléfono> <contraseña>       (chat de ese cliente)
      /reset, !reset, .reset, reiniciar chat
    """
    match = _RESET_COMMAND_RE.match(message or '')
    if not match:
        return None
    return (match.group('password') or '').strip()


def _reset_password_configured() -> bool:
    return bool(getattr(settings, 'CHAT_RESET_PASSWORD', ''))


def _reset_password_ok(candidate: str) -> bool:
    """Compara la contraseña en tiempo constante."""
    expected = getattr(settings, 'CHAT_RESET_PASSWORD', '') or ''
    if not expected:
        return False
    return hmac.compare_digest(
        (candidate or '').encode('utf-8'),
        expected.encode('utf-8'),
    )


def _reset_payload(reply: str, deleted: int, session_id: str = '',
                   reset: bool = True) -> dict:
    payload = {
        'reply':              reply,
        'reset':              reset,
        'deleted':            deleted,
        'is_lead':            False,
        'wants_call':         False,
        'interview_complete': False,
    }
    if session_id:
        payload['session_id'] = session_id
    return payload


def _truthy(value) -> bool:
    if value is True:
        return True
    return str(value).strip().lower() in ('true', '1', 'yes', 'si', 'sí', 'all')


# ── Pausar / reactivar el bot por contacto (solo testing / uso del negocio) ──

_CONTROL_COMMANDS = {
    'stop':    'stop',
    'pausar':  'stop',
    'detener': 'stop',
    'start':   'start',
    'reanudar': 'start',
    'activar': 'start',
    'status':  'status',
    'pausados': 'status',
    'estado':  'status',
    'admin':   'admin',
    'help':    'admin',
    'comandos': 'admin',
    'ayuda':   'admin',
}

_CONTROL_COMMAND_RE = re.compile(
    r'^\s*[#/!.]\s*(?P<command>[a-zA-ZáéíóúñÁÉÍÓÚÑ]+)\b\s*(?P<args>.*)$',
    re.IGNORECASE | re.DOTALL,
)


def _parse_control_command(message: str):
    """
    Devuelve (acción, argumentos) si el mensaje es un comando de control,
    o None si es un mensaje normal.

    Acciones: stop | start | status
    """
    match = _CONTROL_COMMAND_RE.match(message or '')
    if not match:
        return None
    action = _CONTROL_COMMANDS.get(match.group('command').strip().lower())
    if not action:
        return None
    return action, (match.group('args') or '').strip()


def _phone_key(value: str) -> str:
    """
    Normaliza un teléfono para compararlo: solo dígitos. Para números
    chilenos deja los últimos 9 dígitos (9XXXXXXXX), así da lo mismo escribir
    +56912345678 o 912345678.
    """
    digits = re.sub(r'\D', '', value or '')
    if digits.startswith('56') and len(digits) > 9:
        digits = digits[-9:]
    return digits


def _display_phone(value: str) -> str:
    raw = (value or '').strip().strip('"\'')
    digits = _phone_key(raw)
    if len(digits) == 9:
        return f'+56{digits}'
    return raw


def _contact_key(value: str) -> str:
    """
    Identificador estable de una conversación.

    Si el valor trae dígitos se usa el teléfono normalizado. Si no (la app
    Android puede mandar el nombre del contacto en `contact_phone`), se usa el
    texto normalizado, así la pausa funciona igual.
    """
    return _phone_key(value) or _normalize(value)


def _remember_reply(tenant_id: str, session_id: str, reply: str) -> None:
    """Registra la respuesta para que su eco no se trate como mensaje nuevo."""
    try:
        remember_outgoing(tenant_id, session_id, reply)
    except Exception:
        logger.exception("No pude registrar el eco de la respuesta")


def _contact_keys(contact_phone: str, contact_name: str) -> list:
    """
    Claves con las que se identifica una conversación. Con un teléfono real se
    usa solo ese teléfono; si la app manda un nombre, se usan también el nombre
    del contacto y el identificador recibido.
    """
    keys = [_contact_key(contact_phone)]
    if not _phone_key(contact_phone):
        keys.append(_contact_key(contact_name))
    unique = []
    for key in keys:
        if key and key not in unique:
            unique.append(key)
    return unique


def _is_contact_paused(tenant_id: str, contact_phone: str,
                       contact_name: str = '') -> bool:
    return any(
        is_contact_paused(tenant_id, key)
        for key in _contact_keys(contact_phone, contact_name)
    )


def _pause_current_contact(tenant_id: str, contact_phone: str,
                           contact_name: str, typed_phone: str,
                           typed_display: str = '') -> None:
    """
    Pausa también la conversación desde la que se envió el comando.

    La app puede identificar al contacto con un nombre o con un LID de WhatsApp
    (`123456789012345@lid`), que no coinciden con el teléfono escrito en el
    comando. Esa conversación se pausa igual y queda ligada al teléfono para
    poder reactivarla con `#start <teléfono>`.
    """
    display = typed_display or contact_phone or contact_name or typed_phone
    for key in _contact_keys(contact_phone, contact_name):
        if key != typed_phone:
            pause_contact(
                tenant_id, key, display, linked_phone=typed_phone
            )


def _resume_current_contact(tenant_id: str, contact_phone: str,
                            contact_name: str, typed_phone: str) -> None:
    """Contraparte de _pause_current_contact para #start."""
    for key in _contact_keys(contact_phone, contact_name):
        if key != typed_phone:
            resume_contact(tenant_id, key)


def _control_password() -> str:
    """Contraseña de control: CHAT_CONTROL_PASSWORD o, si no, CHAT_RESET_PASSWORD."""
    return (
        getattr(settings, 'CHAT_CONTROL_PASSWORD', '')
        or getattr(settings, 'CHAT_RESET_PASSWORD', '')
    )


def _control_password_ok(candidate: str) -> bool:
    expected = _control_password()
    if not expected:
        return False
    return hmac.compare_digest(
        (candidate or '').encode('utf-8'),
        expected.encode('utf-8'),
    )


def _split_phone_and_password(args: str):
    """
    Separa los argumentos de #stop/#start: '<teléfono> <contraseña>'.
    La contraseña es la última palabra, así el teléfono puede llevar espacios.
    """
    args = (args or '').strip()
    if not args:
        return '', ''
    parts = args.rsplit(None, 1)
    if len(parts) == 1:
        return parts[0].strip().strip('"\''), ''
    phone_part, password = parts
    return phone_part.strip().strip('"\''), password.strip()


def _split_optional_phone_and_password(args: str):
    """
    Para #reset:
      '<clave>'              -> reinicia el chat actual
      '<teléfono> <clave>'   -> reinicia el chat de ese teléfono
    Devuelve (phone_key, display_phone, password, targeted).
    """
    args = (args or '').strip()
    if not args:
        return '', '', '', False
    parts = args.rsplit(None, 1)
    if len(parts) == 2:
        phone_part, password = parts
        phone = _phone_key(phone_part)
        if len(phone) >= 9:
            return phone, _display_phone(phone_part), password.strip(), True
    return '', '', args, False


def _reset_sessions_for_phone(tenant_id: str, phone: str) -> int:
    """Borra el historial de todas las sesiones que correspondan a ese teléfono."""
    sessions = [
        session_id
        for session_id in list_session_ids(tenant_id)
        if _phone_key(str(session_id).rsplit('_', 1)[-1]) == phone
    ]
    return reset_sessions(tenant_id, sessions)


def _admin_help_text(tenant_id: str) -> str:
    paused_count = len(list_paused_contacts(tenant_id))
    reset_state = 'activado' if _reset_password_configured() else 'desactivado'
    control_state = 'activado' if _control_password() else 'desactivado'
    return (
        '*Comandos del bot*\n\n'
        '*#admin CLAVE*\n'
        'Muestra esta ayuda.\n\n'
        '*#reset CLAVE*\n'
        'Reinicia el chat actual.\n\n'
        '*#reset +569XXXXXXXX CLAVE*\n'
        'Reinicia el chat de ese cliente.\n\n'
        '*#stop +569XXXXXXXX CLAVE*\n'
        'Pausa el bot para ese cliente (respondes tú).\n\n'
        '*#start +569XXXXXXXX CLAVE*\n'
        'Reactiva el bot para ese cliente.\n\n'
        '*#status CLAVE*\n'
        'Muestra los chats pausados.\n\n'
        '*Estado actual*\n'
        f'Reinicio: {reset_state}\n'
        f'Control: {control_state}\n'
        f'Chats pausados: {paused_count}\n\n'
        'También sirven #help, #comandos y #ayuda.'
    )


def _control_payload(reply: str, action: str, paused: bool) -> dict:
    return {
        'reply':              reply,
        'control':            action,
        'paused':             paused,
        'is_lead':            False,
        'wants_call':         False,
        'interview_complete': False,
    }


def _paused_payload() -> dict:
    payload = _ignored_payload('paused')
    payload['paused'] = True
    return payload



# ── Mixin compartido ─────────────────────────────────────────────────────────

class TenantMixin:
    """Extrae el tenant_id del payload JWT en cada request."""
    def get_tenant_id(self):
        return getattr(self.request.auth, 'payload', {}).get('tenant_id', 'default')


# ── Webhook genérico (testing / integraciones externas) ──────────────────────

class ChatWebhookView(TenantMixin, APIView):
    """
    POST /api/webhook/chat/
    Recibe mensaje de texto, llama a Groq y guarda en Mongo.
    """
    parser_classes = [JSONParser]

    def post(self, request):
        data       = request.data
        tenant_id  = self.get_tenant_id()
        session_id = data.get('session_id', '')
        message    = data.get('text_content', '').strip()

        if not session_id or not message:
            return Response(
                {'error': 'session_id y text_content requeridos'},
                status=400
            )

        interaction_id = create_interaction({
            'tenant_id':    tenant_id,
            'session_id':   session_id,
            'message_type': 'text',
            'platform':     data.get('platform', 'api'),
            'sender_phone': data.get('sender_phone', ''),
            'sender_name':  data.get('sender_name', ''),
            'text_content': message,
        })

        result = get_response(session_id, message)
        update_bot_response(
            interaction_id,
            result['response'],
            result['is_lead'],
            result.get('wants_call', False),
            result.get('interview_complete', False),
        )

        if result['is_lead']:
            from notifications.fcm_service import notify_new_lead
            notify_new_lead(
                tenant_id, interaction_id,
                data.get('sender_name', ''), message
            )

        return Response({
            'interaction_id': interaction_id,
            'response':       result['response'],
            'is_lead':        result['is_lead'],
        })


# ── WhatsApp — llamados desde la app Android ─────────────────────────────────

class WhatsAppMessageView(TenantMixin, APIView):
    """
    POST /api/whatsapp/message/
    La app Android manda aquí cada mensaje de texto que llega a WhatsApp.
    Groq genera la respuesta y la app la escribe automáticamente.
    """
    parser_classes = [JSONParser]

    def post(self, request):
        try:
            data          = request.data
            tenant_id     = self.get_tenant_id()
            contact_name  = data.get('contact_name', '').strip()
            contact_phone = data.get('contact_phone', '').strip()
            message       = data.get('message', '').strip()
            message_type  = data.get('message_type', 'text')

            if not contact_phone:
                return Response({'error': 'contact_phone requerido'}, status=400)
            if not message:
                return Response({'error': 'message requerido'}, status=400)

            session_id = f"{tenant_id}_{contact_phone}"

            # ── 0) Reinicio manual del chat (solo testing, con contraseña).
            # Va antes de las guardas anti-eco/duplicados y NO se guarda en
            # Mongo, para que la contraseña no quede persistida.
            reset_args = _parse_reset_command(message)
            if reset_args is not None:
                if not _reset_password_configured():
                    reply = 'El reinicio de chat está deshabilitado.'
                    _remember_reply(tenant_id, session_id, reply)
                    return Response(_reset_payload(
                        reply, 0, session_id, reset=False,
                    ))

                target_phone, target_display, reset_password, targeted = (
                    _split_optional_phone_and_password(reset_args)
                )
                if not _reset_password_ok(reset_password):
                    reply = 'No pude reiniciar el chat: contraseña incorrecta.'
                    _remember_reply(tenant_id, session_id, reply)
                    return Response(_reset_payload(
                        reply, 0, session_id, reset=False,
                    ))

                if targeted:
                    deleted = _reset_sessions_for_phone(tenant_id, target_phone)
                    logger.info(
                        "Chat reiniciado por comando: teléfono=%s borrados=%s",
                        target_display, deleted,
                    )
                    if deleted:
                        reply = (
                            f'Listo, reinicié el chat de {target_display}. '
                            f'Borré {deleted} mensajes.'
                        )
                    else:
                        reply = (
                            f'No encontré historial para {target_display}; '
                            'ese chat ya está limpio.'
                        )
                    _remember_reply(
                        tenant_id, f'{tenant_id}_{target_display}', reply
                    )
                    return Response(_reset_payload(
                        reply, deleted, f'{tenant_id}_{target_display}',
                    ))

                deleted = reset_session(tenant_id, session_id)
                logger.info(
                    "Chat reiniciado por comando: sesión=%s borrados=%s",
                    session_id, deleted,
                )
                reply = (
                    f'Listo, reinicié este chat. Borré {deleted} mensajes. '
                    'Puedes escribir de nuevo para empezar.'
                )
                _remember_reply(tenant_id, session_id, reply)
                return Response(_reset_payload(
                    reply,
                    deleted,
                    session_id,
                ))

            # ── 0b) Pausar / reactivar el bot para un contacto.
            # También se intercepta antes de las guardas y no se guarda en Mongo.
            control = _parse_control_command(message)
            if control is not None:
                action, args = control
                if not _control_password():
                    reply = 'El control del bot está deshabilitado.'
                    _remember_reply(tenant_id, session_id, reply)
                    return Response(_control_payload(reply, action, False))

                if action == 'admin':
                    if not _control_password_ok(args):
                        reply = (
                            'No pude mostrar la ayuda: contraseña incorrecta.'
                        )
                    else:
                        reply = _admin_help_text(tenant_id)
                    _remember_reply(tenant_id, session_id, reply)
                    return Response(_control_payload(reply, action, False))

                if action == 'status':
                    if not _control_password_ok(args):
                        reply = (
                            'No pude consultar los chats pausados: '
                            'contraseña incorrecta.'
                        )
                    else:
                        paused = list_paused_contacts(tenant_id)
                        if not paused:
                            reply = 'No hay chats pausados.'
                        else:
                            numbers = []
                            for doc in paused:
                                label = str(
                                    doc.get('display_phone') or doc.get('phone')
                                )
                                # Un mismo cliente puede tener una pausa por
                                # teléfono y otra por LID: se muestra una vez.
                                if label and label not in numbers:
                                    numbers.append(label)
                            reply = 'Chats pausados:\n' + '\n'.join(numbers)
                    _remember_reply(tenant_id, session_id, reply)
                    return Response(_control_payload(reply, action, False))

                phone_token, password = _split_phone_and_password(args)
                phone = _phone_key(phone_token)
                if not phone:
                    reply = f'Uso: #{action} +569XXXXXXXX <contraseña>'
                    _remember_reply(tenant_id, session_id, reply)
                    return Response(_control_payload(reply, action, False))
                if not _control_password_ok(password):
                    reply = (
                        'No pude cambiar el control del chat: '
                        'contraseña incorrecta.'
                    )
                    _remember_reply(tenant_id, session_id, reply)
                    return Response(_control_payload(reply, action, False))

                display = _display_phone(phone_token)
                if action == 'stop':
                    pause_contact(tenant_id, phone, display)
                    _pause_current_contact(
                        tenant_id, contact_phone, contact_name, phone, display
                    )
                    logger.info(
                        "Bot pausado para %s (tenant=%s)", display, tenant_id
                    )
                    reply = (
                        f'Listo, pausé el bot para {display}. '
                        'Ahora puedes responder tú. '
                        f'Para reactivarlo: #start {display} <contraseña>.'
                    )
                    _remember_reply(tenant_id, session_id, reply)
                    return Response(_control_payload(reply, action, True))

                resume_contact(tenant_id, phone)
                _resume_current_contact(
                    tenant_id, contact_phone, contact_name, phone
                )
                logger.info(
                    "Bot reactivado para %s (tenant=%s)", display, tenant_id
                )
                reply = f'Listo, reactivé el bot para {display}.'
                _remember_reply(tenant_id, session_id, reply)
                return Response(_control_payload(reply, action, False))

            # ── 1) Mensaje enviado por el propio negocio (si la app lo informa).
            if _is_outgoing(data):
                return Response(_ignored_payload('outgoing_message'))

            # ── 2) Chat pausado manualmente por el negocio: no responder.
            if _is_contact_paused(tenant_id, contact_phone, contact_name):
                return Response(_paused_payload())

            # ── 3) ID de WhatsApp ya procesado (wamid / message_id).
            message_id = str(
                data.get('message_id') or data.get('wamid') or ''
            ).strip()
            if message_id:
                previous = find_by_message_id(tenant_id, message_id)
                if previous:
                    return Response(_duplicate_payload(previous))

            # ── 4) Auto-eco de respuestas que no se guardan como interacción
            # (comandos, reset, ayuda). La app puede reenviar el mensaje que
            # acaba de escribir el bot como si fuera del cliente.
            if is_recent_outgoing(
                tenant_id,
                message,
                settings.WHATSAPP_SELF_MESSAGE_WINDOW_SECONDS,
            ):
                return Response(_ignored_payload('own_message'))

            # Auto-eco: el texto es la última respuesta que envió el bot.
            echo = find_last_bot_response(
                session_id,
                settings.WHATSAPP_SELF_MESSAGE_WINDOW_SECONDS,
            )
            if not (
                echo and _normalize(echo.get('bot_response')) == _normalize(message)
            ):
                echo = find_recent_bot_response(
                    tenant_id,
                    message,
                    settings.WHATSAPP_SELF_MESSAGE_WINDOW_SECONDS,
                )
            if echo and (
                _normalize(echo.get('bot_response')) == _normalize(message)
            ):
                return Response(_ignored_payload(
                    'own_message', str(echo.get('_id', ''))
                ))

            # ── 5) Mismo mensaje del cliente ya respondido hace poco.
            repeated = find_recent_by_text(
                session_id,
                message,
                settings.WHATSAPP_DUPLICATE_WINDOW_SECONDS,
            )
            if repeated:
                return Response(_duplicate_payload(repeated))

            # ── 6) Pausa opcional antes de responder.
            delay = getattr(settings, 'WHATSAPP_RESPONSE_DELAY_SECONDS', 0) or 0
            if delay > 0:
                time.sleep(delay)

            # ── 7) ID determinista: corta duplicados concurrentes entre workers.
            interaction_id = _dedupe_id(tenant_id, session_id, message)
            try:
                create_interaction({
                    '_id':          interaction_id,
                    'tenant_id':    tenant_id,
                    'session_id':   session_id,
                    'message_type': message_type,
                    'platform':     'whatsapp',
                    'sender_phone': contact_phone,
                    'sender_name':  contact_name,
                    'text_content': message,
                    'message_id':   message_id,
                })
            except DuplicateKeyError:
                existing = get_interaction(interaction_id) or {}
                return Response(_duplicate_payload(existing))

            result = get_response(session_id, message)
            update_bot_response(
                interaction_id,
                result['response'],
                result['is_lead'],
                result.get('wants_call', False),
                result.get('interview_complete', False),
            )

            # ── Notificaciones según el estado del lead ──────────────────────
            if result['is_lead']:
                from notifications.fcm_service import notify_new_lead
                notify_new_lead(tenant_id, interaction_id, contact_name, message)

            return Response({
                'reply':              result['response'],
                'is_lead':            result['is_lead'],
                'wants_call':         result['wants_call'],
                'interview_complete': result['interview_complete'],
                'interaction_id':     interaction_id,
            })

        except Exception as e:
            logger.exception("Error en WhatsAppMessageView")
            return Response({
                "error": str(e),
                "traceback": traceback.format_exc(),
            }, status=500)


class WhatsAppAudioView(TenantMixin, APIView):
    """
    POST /api/whatsapp/audio/
    La app Android manda un audio de WhatsApp (.ogg / .m4a).
    Whisper transcribe, Groq responde, la app escribe la respuesta.
    """
    parser_classes = [MultiPartParser]

    def post(self, request):
        audio_file    = request.FILES.get('audio')
        contact_phone = request.data.get('contact_phone', '').strip()
        contact_name  = request.data.get('contact_name', '').strip()
        tenant_id     = self.get_tenant_id()

        if not contact_phone:
            return Response({'error': 'contact_phone requerido'}, status=400)
        if not audio_file:
            return Response({'error': 'audio requerido'}, status=400)
        if _is_outgoing(request.data):
            return Response(_ignored_payload('outgoing_message'))
        if _is_contact_paused(tenant_id, contact_phone, contact_name):
            return Response(_paused_payload())

        fmt = audio_file.name.split('.')[-1].lower()
        tmp = tempfile.NamedTemporaryFile(suffix=f'.{fmt}', delete=False)
        for chunk in audio_file.chunks():
            tmp.write(chunk)
        tmp.close()

        try:
            transcription = transcribe(tmp.name)
            message       = transcription['text']
            session_id    = f"{tenant_id}_{contact_phone}"

            interaction_id = create_interaction({
                'tenant_id':    tenant_id,
                'session_id':   session_id,
                'message_type': 'audio',
                'platform':     'whatsapp',
                'sender_phone': contact_phone,
                'sender_name':  contact_name,
                'text_content': message,
                'audio': {
                    'original_filename':        audio_file.name,
                    'format':                   fmt,
                    'storage_url':              '',
                    'transcription':            message,
                    'transcription_confidence': transcription['confidence'],
                },
            })

            result = get_response(session_id, message)
            update_bot_response(
                interaction_id,
                result['response'],
                result['is_lead'],
                result.get('wants_call', False),
                result.get('interview_complete', False),
            )

            if result['is_lead']:
                from notifications.fcm_service import notify_new_lead
                notify_new_lead(tenant_id, interaction_id, contact_name, message)

            return Response({
                'transcription':      message,
                'reply':              result['response'],
                'is_lead':            result['is_lead'],
                'wants_call':         result['wants_call'],
                'interview_complete': result['interview_complete'],
                'interaction_id':     interaction_id,
            })
        finally:
            os.unlink(tmp.name)


# ── Reinicio de chat por API (solo testing) ──────────────────────────────────

class ResetChatView(TenantMixin, APIView):
    """
    POST /api/whatsapp/reset/
    Borra el historial de un chat (o de todos los chats del tenant).

    Body JSON:
      {
        "password": "clave-configurada-en-CHAT_RESET_PASSWORD",
        "contact_phone": "+56911111111",   # para borrar una sola conversación
        "all": true                        # o true para borrar todo el tenant
      }
    """
    parser_classes = [JSONParser]

    def post(self, request):
        if not _reset_password_configured():
            return Response(
                {'error': 'El reinicio de chat está deshabilitado.'},
                status=403,
            )

        password = str(request.data.get('password') or '')
        if not _reset_password_ok(password):
            return Response({'error': 'Contraseña incorrecta.'}, status=403)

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
            "Reset de sesión por API: sesión=%s borrados=%s",
            session_id, deleted,
        )
        return Response({
            'reset':      True,
            'scope':      'session',
            'session_id': session_id,
            'deleted':    deleted,
        })


# ── Audio genérico (testing) ──────────────────────────────────────────────────

class AudioTranscribeView(TenantMixin, APIView):
    """
    POST /api/audio/transcribe/
    Transcripción directa para testing. En producción usar /api/whatsapp/audio/.
    """
    parser_classes = [MultiPartParser]

    def post(self, request):
        audio_file = request.FILES.get('audio')
        session_id = request.data.get('session_id', '')

        if not audio_file or not session_id:
            return Response(
                {'error': 'audio y session_id requeridos'},
                status=400
            )

        fmt = audio_file.name.split('.')[-1].lower()
        tmp = tempfile.NamedTemporaryFile(suffix=f'.{fmt}', delete=False)
        for chunk in audio_file.chunks():
            tmp.write(chunk)
        tmp.close()

        try:
            transcription  = transcribe(tmp.name)
            message        = transcription['text']
            tenant_id      = self.get_tenant_id()

            interaction_id = create_interaction({
                'tenant_id':    tenant_id,
                'session_id':   session_id,
                'message_type': 'audio',
                'platform':     request.data.get('platform', 'api'),
                'sender_phone': request.data.get('sender_phone', ''),
                'text_content': message,
                'audio': {
                    'original_filename':        audio_file.name,
                    'format':                   fmt,
                    'storage_url':              '',
                    'transcription':            message,
                    'transcription_confidence': transcription['confidence'],
                },
            })

            result = get_response(session_id, message)
            update_bot_response(
                interaction_id,
                result['response'],
                result['is_lead'],
                result.get('wants_call', False),
                result.get('interview_complete', False),
            )

            return Response({
                'interaction_id':      interaction_id,
                'transcription':       message,
                'response':            result['response'],
                'is_lead':             result['is_lead'],
                'wants_call':          result['wants_call'],
                'interview_complete':  result['interview_complete'],
            })
        finally:
            os.unlink(tmp.name)


# ── Salud del servicio ───────────────────────────────────────────────────────

class HealthView(APIView):
    """
    GET /api/health/
    Comprueba PostgreSQL y MongoDB con timeouts cortos.
    Público y sin datos sensibles: sirve para detectar si la app puede
    conectarse a sus bases de datos.
    """
    authentication_classes = []
    permission_classes = [AllowAny]

    def get(self, request):
        from django.db import connections

        status = {
            'status': 'ok',
            'postgres': 'ok',
            'mongo': 'ok',
        }
        http_status = 200

        try:
            with connections['default'].cursor() as cursor:
                cursor.execute('SELECT 1')
        except Exception as exc:
            status['postgres'] = 'error'
            status['postgres_error'] = type(exc).__name__
            status['status'] = 'error'
            http_status = 503

        try:
            from core.mongo import get_db
            get_db().client.admin.command('ping')
        except Exception as exc:
            status['mongo'] = 'error'
            status['mongo_error'] = type(exc).__name__
            status['status'] = 'error'
            http_status = 503

        return Response(status, status=http_status)


# ── Leads ─────────────────────────────────────────────────────────────────────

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
    Estados válidos: lead_captured → contacted → in_progress → closed | lost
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
                {'error': f'Status inválido. Opciones: {VALID}'},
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


# ── Device Token ──────────────────────────────────────────────────────────────

class RegisterDeviceView(TenantMixin, APIView):
    """
    POST /api/auth/register-device/
    La app Android registra su token FCM al iniciar sesión.
    """
    parser_classes = [JSONParser]

    def post(self, request):
        from chats.models import DeviceToken

        token = request.data.get('fcm_token', '').strip()
        if not token:
            return Response({'error': 'fcm_token requerido'}, status=400)

        try:
            vendedor = request.user.vendedor
        except Exception:
            return Response(
                {'error': 'Usuario sin vendedor asignado'},
                status=400
            )

        DeviceToken.objects.update_or_create(
            vendedor=vendedor,
            defaults={'token': token, 'is_active': True}
        )

        return Response({'status': 'token registrado'})


import os
import time
import tempfile
import traceback
import logging
from django.conf import settings
from pymongo.errors import DuplicateKeyError
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework.parsers import (
    MultiPartParser,
    JSONParser,
)
from ..agent_tools import agent_actions
from ..repository import (
    create_interaction,
    update_bot_response,
    get_interaction,
    find_by_message_id,
    find_recent_by_text,
    find_last_bot_response,
    find_recent_bot_response,
    reset_session,
    list_paused_contacts,
    is_recent_outgoing,
)
from ..groq_service import get_response
from ..audio_service import transcribe
from ..services.control import (
    LOOP_TEXT,
    stop_if_loop,
    _normalize,
    _is_outgoing,
    _ignored_payload,
    _duplicate_payload,
    _dedupe_id,
    _parse_reset_command,
    _reset_password_configured,
    _reset_password_ok,
    _reset_payload,
    _parse_control_command,
    _phone_key,
    _display_phone,
    _remember_reply,
    _is_contact_paused,
    _control_password_ok,
    pause_for_command,
    resume_for_command,
    _control_enabled,
    _split_phone_and_password,
    _split_optional_phone_and_password,
    _reset_sessions_for_phone,
    _admin_help_text,
    _control_payload,
    _paused_payload,
)
from .base import TenantMixin

logger = logging.getLogger(__name__)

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

        result = get_response(session_id, message, tenant_id=tenant_id)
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


def _loop_reply(tenant_id, interaction_id, contact_name, message):
    """Cierra un posible bucle: deja la despedida guardada, avisa al negocio y no usa la IA."""
    from notifications.fcm_service import notify_new_lead
    update_bot_response(interaction_id, LOOP_TEXT, handoff=True)
    notify_new_lead(
        tenant_id, interaction_id, contact_name, message,
        title='Bot pausado: demasiados mensajes seguidos',
        push_type='handoff',
    )
    return {
        'reply':              LOOP_TEXT,
        'is_lead':            False,
        'wants_call':         False,
        'interview_complete': False,
        'handoff':            True,
        'interaction_id':     interaction_id,
    }


def process_whatsapp_message(tenant_id, data):
    """
    Procesa un mensaje entrante de WhatsApp (app Android o Cloud API) y
    devuelve el payload de respuesta. Si trae 'error', es un 400.
    """
    contact_name  = data.get('contact_name', '').strip()
    contact_phone = data.get('contact_phone', '').strip()
    message       = data.get('message', '').strip()
    message_type  = data.get('message_type', 'text')

    if not contact_phone:
        return {'error': 'contact_phone requerido'}
    if not message:
        return {'error': 'message requerido'}

    session_id = f"{tenant_id}_{contact_phone}"

    # ── 0) Reinicio manual del chat (solo testing, con contraseña).
    # Va antes de las guardas anti-eco/duplicados y NO se guarda en
    # Mongo, para que la contraseña no quede persistida.
    reset_args = _parse_reset_command(message)
    if reset_args is not None:
        if not _reset_password_configured():
            reply = 'El reinicio de chat está deshabilitado.'
            _remember_reply(tenant_id, session_id, reply)
            return _reset_payload(
                reply, 0, session_id, reset=False,
            )

        target_phone, target_display, reset_password, targeted = (
            _split_optional_phone_and_password(reset_args)
        )
        if not _reset_password_ok(reset_password):
            reply = 'No pude reiniciar el chat: contraseña incorrecta.'
            _remember_reply(tenant_id, session_id, reply)
            return _reset_payload(
                reply, 0, session_id, reset=False,
            )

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
            return _reset_payload(
                reply, deleted, f'{tenant_id}_{target_display}',
            )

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
        return _reset_payload(
            reply,
            deleted,
            session_id,
        )

    # ── 0b) Pausar / reactivar el bot para un contacto.
    # También se intercepta antes de las guardas y no se guarda en Mongo.
    control = _parse_control_command(message)
    if control is not None:
        action, args = control
        if not _control_enabled():
            reply = 'El control del bot está deshabilitado.'
            _remember_reply(tenant_id, session_id, reply)
            return _control_payload(reply, action, False)

        if action == 'admin':
            if not _control_password_ok(args):
                reply = (
                    'No pude mostrar la ayuda: contraseña incorrecta.'
                )
            else:
                reply = _admin_help_text(tenant_id)
            _remember_reply(tenant_id, session_id, reply)
            return _control_payload(reply, action, False)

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
            return _control_payload(reply, action, False)

        phone_token, password = _split_phone_and_password(args)
        phone = _phone_key(phone_token)
        if not phone:
            reply = f'Uso: #{action} +569XXXXXXXX <contraseña>'
            _remember_reply(tenant_id, session_id, reply)
            return _control_payload(reply, action, False)
        if not _control_password_ok(password):
            reply = (
                'No pude cambiar el control del chat: '
                'contraseña incorrecta.'
            )
            _remember_reply(tenant_id, session_id, reply)
            return _control_payload(reply, action, False)

        display = _display_phone(phone_token)
        if action == 'stop':
            pause_for_command(
                tenant_id, phone, display, contact_phone, contact_name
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
            return _control_payload(reply, action, True)

        resume_for_command(
            tenant_id, phone, contact_phone, contact_name
        )
        logger.info(
            "Bot reactivado para %s (tenant=%s)", display, tenant_id
        )
        reply = f'Listo, reactivé el bot para {display}.'
        _remember_reply(tenant_id, session_id, reply)
        return _control_payload(reply, action, False)

    # ── 1) Mensaje enviado por el propio negocio (si la app lo informa).
    if _is_outgoing(data):
        return _ignored_payload('outgoing_message')

    # ── 2) Chat pausado manualmente por el negocio: no responder.
    if _is_contact_paused(tenant_id, contact_phone, contact_name):
        return _paused_payload()

    # ── 3) ID de WhatsApp ya procesado (wamid / message_id).
    message_id = str(
        data.get('message_id') or data.get('wamid') or ''
    ).strip()
    if message_id:
        previous = find_by_message_id(tenant_id, message_id)
        if previous:
            return _duplicate_payload(previous)

    # ── 4) Auto-eco de respuestas que no se guardan como interacción
    # (comandos, reset, ayuda). La app puede reenviar el mensaje que
    # acaba de escribir el bot como si fuera del cliente.
    if is_recent_outgoing(
        tenant_id,
        message,
        settings.WHATSAPP_SELF_MESSAGE_WINDOW_SECONDS,
    ):
        return _ignored_payload('own_message')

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
        return _ignored_payload(
            'own_message', str(echo.get('_id', ''))
        )

    # ── 5) Mismo mensaje del cliente ya respondido hace poco.
    repeated = find_recent_by_text(
        session_id,
        message,
        settings.WHATSAPP_DUPLICATE_WINDOW_SECONDS,
    )
    if repeated:
        return _duplicate_payload(repeated)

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
        return _duplicate_payload(existing)

    if stop_if_loop(tenant_id, session_id, contact_phone, contact_name):
        return _loop_reply(tenant_id, interaction_id, contact_name, message)

    result = get_response(session_id, message, context={
        'tenant_id':      tenant_id,
        'contact_phone':  contact_phone,
        'contact_name':   contact_name,
        'interaction_id': interaction_id,
        'session_id':     session_id,
    })
    update_bot_response(
        interaction_id,
        result['response'],
        result['is_lead'],
        result.get('wants_call', False),
        result.get('interview_complete', False),
        handoff=result.get('handoff', False),
        agent_actions=agent_actions(result.get('tool_calls')),
    )

    # ── Notificaciones según el estado del lead ──────────────────────
    handoff = result.get('handoff', False)
    if handoff:
        from notifications.fcm_service import notify_new_lead
        notify_new_lead(
            tenant_id, interaction_id, contact_name, message,
            title="Cliente pide hablar con una persona",
            push_type='handoff',
        )
    elif result['is_lead']:
        from notifications.fcm_service import notify_new_lead
        notify_new_lead(tenant_id, interaction_id, contact_name, message)

    return {
        'reply':              result['response'],
        'is_lead':            result['is_lead'],
        'wants_call':         result['wants_call'],
        'interview_complete': result['interview_complete'],
        'handoff':            handoff,
        'interaction_id':     interaction_id,
        'mode':               result.get('mode', ''),
        'tool_calls':         result.get('tool_calls') or [],
    }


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
            payload = process_whatsapp_message(self.get_tenant_id(), request.data)
        except Exception as e:
            logger.exception("Error en WhatsAppMessageView")
            return Response({
                "error": str(e),
                "traceback": traceback.format_exc(),
            }, status=500)
        return Response(payload, status=400 if 'error' in payload else 200)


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

            if stop_if_loop(tenant_id, session_id, contact_phone, contact_name):
                return Response({
                    'transcription': message,
                    **_loop_reply(tenant_id, interaction_id, contact_name, message),
                })

            result = get_response(session_id, message, tenant_id=tenant_id)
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

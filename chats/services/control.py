import re
import hmac
import time
import hashlib
import logging
from django.conf import settings
from ..repository import (
    count_recent_messages,
    list_session_ids,
    reset_sessions,
    pause_contact,
    resume_contact,
    is_contact_paused,
    list_paused_contacts,
    remember_outgoing,
)

logger = logging.getLogger(__name__)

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


# (mensajes, minutos): al llegar a esa cantidad se pausa el chat esos mismos minutos.
LOOP_LIMITS = ((30, 60), (80, 24 * 60))
LOOP_TEXT = 'Hemos conversado harto por aquí, así que le paso tu caso a una persona del equipo para que siga contigo.'


def stop_if_loop(tenant_id: str, session_id: str, contact_phone: str, contact_name: str) -> bool:
    """
    Corta un posible bucle (por ejemplo, otro bot al otro lado). Se llama con el mensaje ya
    guardado y antes de usar la IA; True = chat pausado, responder LOOP_TEXT y avisar al negocio.
    """
    for limit, minutes in LOOP_LIMITS:
        count = count_recent_messages(session_id, minutes)
        # Múltiplo y no >=: si el negocio reactiva el chat, el bot tiene otra tanda antes de cortar.
        # shortcut: dos mensajes simultáneos pueden saltarse el múltiplo y cortar en el siguiente;
        # usar un contador atómico si pasa de verdad.
        if count and count % limit == 0:
            for key in _contact_keys(contact_phone, contact_name):
                pause_contact(tenant_id, key, _display_phone(contact_phone), minutes=minutes)
            logger.warning('Posible bucle: chat pausado %s min (tenant=%s)', minutes, tenant_id)
            return True
    return False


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


def pause_for_command(tenant_id: str, typed_phone: str, typed_display: str,
                      contact_phone: str, contact_name: str) -> None:
    """
    Pausa el telefono escrito en el comando y, ademas, el chat desde el que
    se envio (`#stop`). Unico punto de entrada: evita que los tres caminos
    de pausa (comando, webhook y API) se desincronicen.
    """
    pause_contact(tenant_id, typed_phone, typed_display)
    _pause_current_contact(
        tenant_id, contact_phone, contact_name, typed_phone, typed_display
    )


def resume_for_command(tenant_id: str, typed_phone: str,
                       contact_phone: str, contact_name: str) -> None:
    """Contraparte de `pause_for_command` para `#start`."""
    resume_contact(tenant_id, typed_phone)
    _resume_current_contact(tenant_id, contact_phone, contact_name, typed_phone)


def _control_enabled() -> bool:
    """True si hay contrasena de control configurada."""
    return bool(_control_password())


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


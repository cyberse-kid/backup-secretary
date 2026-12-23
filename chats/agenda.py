"""Agenda de cada cliente: horario de atención, citas sin choques y recordatorios."""
import json
import logging
import re
import uuid
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import holidays
from django.conf import settings
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

from core.mongo import col
from .repository import COLLECTION as INTERACTIONS, TZ_NAME

logger = logging.getLogger(__name__)

TZ = ZoneInfo(TZ_NAME)
APPOINTMENTS = 'appointments'
SETTINGS = 'agenda_settings'
KINDS = ('llamada', 'reunion')
STATUSES = ('agendada', 'realizada', 'cancelada')
WEEKDAYS = ('lunes', 'martes', 'miércoles', 'jueves', 'viernes', 'sábado', 'domingo')
MAX_DAYS_AHEAD = 60
MAX_BLOCKED_DATES = 200
HOLIDAYS = holidays.country_holidays('CL')
# Apagada hasta que el dueño guarde su horario: el bot no ofrece horas que nadie definió.
DEFAULT_SETTINGS = {
    'enabled': False, 'days': [1, 2, 3, 4, 5], 'start': '09:00', 'end': '18:00',
    'duration': 60, 'reminder_minutes': 120,
    'holidays_off': True, 'blocked_dates': [],
}


class AgendaConflict(Exception):
    """La hora choca con otra cita agendada."""


def _now():
    return datetime.now(timezone.utc)


def _utc(value: datetime) -> datetime:
    """Mongo devuelve las fechas en UTC pero sin zona."""
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def _minutes(hhmm: str) -> int:
    return int(hhmm[:2]) * 60 + int(hhmm[3:])


# ── Horario ──────────────────────────────────────────────────────────────────

def get_settings(tenant_id: str) -> dict:
    doc = col(SETTINGS).find_one({'_id': tenant_id}) or {}
    return {k: doc.get(k, default) for k, default in DEFAULT_SETTINGS.items()}


def clean_settings(data, current: dict = DEFAULT_SETTINGS) -> dict:
    """
    Valida el horario completo. Lanza ValueError con el motivo.
    holidays_off y blocked_dates son opcionales (apps anteriores no los envían): se conservan los de `current`.
    """
    if not isinstance(data, dict):
        raise ValueError('Formato inválido')
    data = {**{k: current[k] for k in ('holidays_off', 'blocked_dates')}, **data}
    for key in ('enabled', 'holidays_off'):
        if type(data.get(key)) is not bool:
            raise ValueError(f'{key} debe ser true o false')
    blocked = data['blocked_dates']
    if not isinstance(blocked, list) or len(blocked) > MAX_BLOCKED_DATES:
        raise ValueError(f'blocked_dates debe ser una lista de hasta {MAX_BLOCKED_DATES} fechas')
    try:
        blocked = sorted({date.fromisoformat(d).isoformat() for d in blocked})
    except (TypeError, ValueError):
        raise ValueError('blocked_dates debe tener fechas AAAA-MM-DD') from None
    days = data.get('days')
    if not isinstance(days, list) or not days or any(type(d) is not int or not 1 <= d <= 7 for d in days):
        raise ValueError('days debe tener al menos un día, de 1 (lunes) a 7 (domingo)')
    for key in ('start', 'end'):
        if not re.fullmatch(r'([01]\d|2[0-3]):[0-5]\d', str(data.get(key))):
            raise ValueError(f'{key} debe tener formato HH:MM')
    for key, low, high in (('duration', 10, 480), ('reminder_minutes', 10, 2880)):
        if type(data.get(key)) is not int or not low <= data[key] <= high:
            raise ValueError(f'{key} debe ser un entero de {low} a {high}')
    if _minutes(data['start']) + data['duration'] > _minutes(data['end']):
        raise ValueError('En ese horario no cabe ninguna cita')
    return {**{k: data[k] for k in DEFAULT_SETTINGS}, 'days': sorted(set(days)), 'blocked_dates': blocked}


def save_settings(tenant_id: str, data) -> dict:
    clean = clean_settings(data, get_settings(tenant_id))
    col(SETTINGS).update_one({'_id': tenant_id}, {'$set': clean}, upsert=True)
    return clean


# ── Citas ────────────────────────────────────────────────────────────────────

def serialize(doc: dict) -> dict:
    return {
        'id': doc['_id'],
        'starts_at': _utc(doc['starts_at']).astimezone(TZ).isoformat(),
        'ends_at': _utc(doc['ends_at']).astimezone(TZ).isoformat(),
        **{k: doc.get(k, '') for k in (
            'kind', 'status', 'contact_name', 'contact_phone', 'reason', 'source')},
    }


def list_appointments(tenant_id: str, first: date, last: date) -> list:
    since = datetime(first.year, first.month, first.day, tzinfo=TZ)
    end = last + timedelta(days=1)
    until = datetime(end.year, end.month, end.day, tzinfo=TZ)
    cursor = col(APPOINTMENTS).find(
        {'tenant_id': tenant_id, 'starts_at': {'$gte': since, '$lt': until}}).sort('starts_at', 1)
    return [serialize(doc) for doc in cursor]


def _check_free(tenant_id: str, starts_at: datetime, ends_at: datetime, ignore_id: str = '') -> None:
    # shortcut: dos citas simultáneas a la misma hora las corta el índice único; a horas distintas
    # que se traslapan (solo creadas a mano) no, si alguna vez pasa usar un bloqueo por cliente.
    if col(APPOINTMENTS).find_one({
        'tenant_id': tenant_id, 'status': 'agendada', '_id': {'$ne': ignore_id},
        'starts_at': {'$lt': ends_at}, 'ends_at': {'$gt': starts_at},
    }):
        raise AgendaConflict


def _times(config: dict, starts_at: datetime) -> dict:
    """Campos que dependen de la hora. Sin recordatorio si se agenda ya dentro del plazo."""
    starts_at = _utc(starts_at)
    remind_at = starts_at - timedelta(minutes=config['reminder_minutes'])
    return {
        'starts_at': starts_at,
        'ends_at': starts_at + timedelta(minutes=config['duration']),
        'remind_at': remind_at if remind_at > _now() else None,
        'reminded_at': None,
    }


def create_appointment(tenant_id: str, starts_at: datetime, kind: str, contact_name: str = '',
                       contact_phone: str = '', reason: str = '', source: str = 'manual',
                       session_id: str = '', interaction_id: str = '') -> dict:
    """Crea la cita. Lanza AgendaConflict si la hora está ocupada."""
    doc = {
        '_id': str(uuid.uuid4()), 'tenant_id': tenant_id, 'kind': kind, 'status': 'agendada',
        'contact_name': contact_name, 'contact_phone': contact_phone, 'reason': reason,
        'source': source, 'session_id': session_id, 'interaction_id': interaction_id,
        'created_at': _now(), **_times(get_settings(tenant_id), starts_at),
    }
    _check_free(tenant_id, doc['starts_at'], doc['ends_at'])
    try:
        col(APPOINTMENTS).insert_one(doc)
    except DuplicateKeyError:
        raise AgendaConflict from None
    return doc


def update_appointment(tenant_id: str, appointment_id: str, changes: dict):
    """Aplica cambios ya validados. None si no existe; AgendaConflict si choca."""
    query = {'_id': appointment_id, 'tenant_id': tenant_id}
    doc = col(APPOINTMENTS).find_one(query)
    if not doc:
        return None
    changes = dict(changes)
    if 'starts_at' in changes:
        changes.update(_times(get_settings(tenant_id), changes['starts_at']))
    new = {**doc, **changes}
    if new['status'] == 'agendada' and ('starts_at' in changes or doc['status'] != 'agendada'):
        _check_free(tenant_id, _utc(new['starts_at']), _utc(new['ends_at']), appointment_id)
    try:
        return col(APPOINTMENTS).find_one_and_update(
            query, {'$set': changes}, return_document=ReturnDocument.AFTER)
    except DuplicateKeyError:
        raise AgendaConflict from None


def delete_for_contact(tenant_id: str, session_id: str) -> int:
    return col(APPOINTMENTS).delete_many({'tenant_id': tenant_id, 'session_id': session_id}).deleted_count


def next_for_contact(tenant_id: str, session_id: str):
    """La próxima cita vigente de un contacto, o None."""
    return col(APPOINTMENTS).find_one({
        'tenant_id': tenant_id, 'session_id': session_id,
        'status': 'agendada', 'starts_at': {'$gt': _now()},
    }, sort=[('starts_at', 1)])


def is_closed(day: date, config: dict) -> bool:
    return (day.isoweekday() not in config['days'] or day.isoformat() in config['blocked_dates']
            or (config['holidays_off'] and day in HOLIDAYS))


def free_slots(tenant_id: str, day: date, config: dict = None, ignore_id: str = '') -> list:
    """Horas de inicio libres (datetime en hora de Chile) para un día."""
    config = config or get_settings(tenant_id)
    if is_closed(day, config):
        return []
    midnight = datetime(day.year, day.month, day.day, tzinfo=TZ)
    busy = [(_utc(d['starts_at']), _utc(d['ends_at'])) for d in col(APPOINTMENTS).find({
        'tenant_id': tenant_id, 'status': 'agendada', '_id': {'$ne': ignore_id},
        'starts_at': {'$lt': midnight + timedelta(days=1)}, 'ends_at': {'$gt': midnight},
    })]
    slots, length = [], timedelta(minutes=config['duration'])
    last = _minutes(config['end']) - config['duration']
    for minute in range(_minutes(config['start']), last + 1, config['duration']):
        local = midnight.replace(hour=minute // 60, minute=minute % 60)
        start = local.astimezone(timezone.utc)
        if start > _now() and not any(start < b_end and start + length > b_start for b_start, b_end in busy):
            slots.append(local)
    return slots


def next_free_days(tenant_id: str, first: date, config: dict, count: int = 3, ignore_id: str = '') -> dict:
    """Los próximos `count` días con horas libres: {'jueves 2026-12-24': ['09:00', ...]}."""
    days = {}
    for offset in range(14):
        day = first + timedelta(days=offset)
        slots = free_slots(tenant_id, day, config, ignore_id)
        if slots:
            days[f'{WEEKDAYS[day.weekday()]} {day}'] = [f'{s:%H:%M}' for s in slots]
            if len(days) == count:
                break
    return days


def describe(starts_at: datetime) -> str:
    local = _utc(starts_at).astimezone(TZ)
    return f'{WEEKDAYS[local.weekday()]} {local:%d-%m-%Y} a las {local:%H:%M}'


def agenda_prompt(tenant_id: str, session_id: str) -> str:
    """Contexto de agenda para el agente; '' si está apagada o Mongo falla."""
    try:
        config = get_settings(tenant_id)
        if not config['enabled']:
            return ''
        current = next_for_contact(tenant_id, session_id)
    except Exception as e:
        logger.warning('No se pudo leer la agenda: %s', e)
        return ''
    now = _now().astimezone(TZ)
    # El modelo se equivoca al calcular fechas: se le dan ya resueltas.
    calendar = ', '.join(
        f"{WEEKDAYS[d.weekday()]} {d}{' (no se atiende)' if is_closed(d, config) else ''}" for d in (now.date() + timedelta(days=i) for i in range(1, 8)))
    text = (
        f"\n\nAGENDA\n- Ahora es {WEEKDAYS[now.weekday()]} {now:%Y-%m-%d %H:%M} (hora de Chile). "
        f"Próximos días: {calendar}.\n"
        "- Si el cliente quiere juntarse o que lo llamen y no ha dicho la hora, usa "
        "consultar_horas_libres y ofrécele dos o tres. No propongas días en que no se atiende.\n"
        "- Apenas el cliente diga día y hora, tu primera acción es agendar_cita, antes de "
        "preguntar cualquier otra cosa.\n"
        "- Nunca digas que algo quedó agendado, cambiado o cancelado si la herramienta no "
        "respondió ok. Al confirmar, repite el día y la hora.\n"
    )
    if current:
        text += (f"- Este cliente ya tiene {current['kind']} el {describe(current['starts_at'])}. "
                 "Para cambiarla usa agendar_cita con la hora nueva; para anularla, cancelar_cita.\n")
    return text


# ── Recordatorios ────────────────────────────────────────────────────────────

def _remind_contact(doc: dict, when: str) -> bool:
    """WhatsApp al cliente: texto libre dentro de las 24 h de su último mensaje; si no, plantilla."""
    from .models import Tenant
    from .whatsapp_cloud import send_template, send_text
    phone = re.sub(r'\D', '', doc.get('contact_phone') or '')
    tenant = Tenant.objects.filter(slug=doc['tenant_id'], is_active=True).first()
    # Sin número propio en Meta no se envía: saldría desde el número de otro negocio.
    if not phone or not tenant or not tenant.whatsapp_phone_number_id:
        return False
    name = doc.get('contact_name') or 'cliente'
    recent = doc.get('session_id') and col(INTERACTIONS).find_one({
        'tenant_id': doc['tenant_id'], 'session_id': doc['session_id'],
        'created_at': {'$gt': _now() - timedelta(hours=23, minutes=50)},
    })
    if recent:
        what = 'tu llamada' if doc['kind'] == 'llamada' else 'tu reunión'
        return send_text(
            phone, f'Hola {name}, te recordamos {what} con {tenant.name}: {when}. '
                   'Si necesitas cambiarla, respóndenos por aquí.',
            phone_number_id=tenant.whatsapp_phone_number_id)
    if not settings.WHATSAPP_REMINDER_TEMPLATE:
        return False
    return send_template(phone, settings.WHATSAPP_REMINDER_TEMPLATE, [name, tenant.name, when],
                         phone_number_id=tenant.whatsapp_phone_number_id)


def send_due_reminders() -> int:
    """Envía los recordatorios que ya tocan. Cada cita se reclama antes, así no se avisa dos veces."""
    from notifications.fcm_service import notify_tenant
    sent = 0
    while True:
        now = _now()
        doc = col(APPOINTMENTS).find_one_and_update(
            {'status': 'agendada', 'reminded_at': None, 'remind_at': {'$lte': now},
             'starts_at': {'$gt': now}},
            {'$set': {'reminded_at': now}})
        if not doc:
            return sent
        sent += 1
        when = describe(doc['starts_at'])
        who = doc.get('contact_name') or doc.get('contact_phone') or 'un cliente'
        channels = []
        try:
            title = 'Tienes una llamada' if doc['kind'] == 'llamada' else 'Tienes una reunión'
            body = f'Con {who}, {when}.' + (f" {doc['reason']}" if doc.get('reason') else '')
            if notify_tenant(doc['tenant_id'], title, body, {
                'type': 'appointment_reminder', 'appointment_id': doc['_id'],
                'starts_at': serialize(doc)['starts_at'],
            }):
                channels.append('app')
        except Exception:
            logger.exception('Recordatorio: falló el aviso al dueño')
        try:
            if _remind_contact(doc, when):
                channels.append('whatsapp')
        except Exception:
            logger.exception('Recordatorio: falló el WhatsApp al cliente')
        if not channels:
            logger.warning('Recordatorio sin entregar: cita %s', doc['_id'])
        elif doc.get('interaction_id'):
            # Así aparece en el panel del agente, junto a la conversación donde se agendó.
            col(INTERACTIONS).update_one({'_id': doc['interaction_id']}, {'$push': {'agent_actions': {
                'kind': 'recordatorio',
                'arguments': json.dumps({'cita': when, 'enviado_por': ' y '.join(channels)}, ensure_ascii=False),
            }}})

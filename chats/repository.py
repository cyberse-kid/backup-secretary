# chats/repository.py
from datetime import datetime, timezone, timedelta
from typing import Optional
import hashlib
import json
import re
import uuid
from core.mongo import col

COLLECTION = 'chat_interactions'


def _now():
    return datetime.now(timezone.utc)


def create_interaction(data: dict) -> str:
    """Inserta una interacción nueva y devuelve su ID."""
    doc = {
        '_id':          data.get('_id') or str(uuid.uuid4()),
        'tenant_id':    data['tenant_id'],
        'session_id':   data['session_id'],
        'message_type': data.get('message_type', 'text'),   # text | audio | mixed
        'platform':     data.get('platform', 'api'),
        'sender_phone': data.get('sender_phone', ''),
        'sender_name':  data.get('sender_name', ''),
        'text_content': data.get('text_content', ''),
        'audio':        data.get('audio'),
        'message_id':   data.get('message_id', ''),
        'bot_response': '',
        'status':       'pending',     # pending → processing → responded → lead_captured
        'is_lead':      False,
        'wants_call':   False,
        'interview_complete': False,
        'created_at':   _now(),
        'updated_at':   _now(),
    }
    col(COLLECTION).insert_one(doc)
    return doc['_id']


def get_interaction(interaction_id: str) -> Optional[dict]:
    return col(COLLECTION).find_one({'_id': interaction_id})


MEMORY_COLLECTION = 'contact_memory'
MAX_MEMORY_FACTS = 15


def remember_contact(tenant_id: str, session_id: str, fact: str = '', lead: dict = None) -> None:
    """Agrega a la ficha del contacto un dato suelto y/o los datos de lead que no vengan vacíos."""
    update = {'$set': {
        'tenant_id': tenant_id, 'updated_at': _now(),
        **{f'lead.{k}': v for k, v in (lead or {}).items() if v},
    }}
    if fact:
        update['$push'] = {'facts': {
            '$each': [{'text': fact, 'at': _now()}], '$slice': -MAX_MEMORY_FACTS}}
    col(MEMORY_COLLECTION).update_one({'_id': session_id}, update, upsert=True)


def get_contact_memory(tenant_id: str, session_id: str) -> Optional[dict]:
    return col(MEMORY_COLLECTION).find_one({'_id': session_id, 'tenant_id': tenant_id})


def reset_session(tenant_id: str, session_id: str) -> int:
    """Borra el historial y la ficha de una conversación. Devuelve cuántos mensajes borró."""
    col(MEMORY_COLLECTION).delete_one({'_id': session_id, 'tenant_id': tenant_id})
    result = col(COLLECTION).delete_many({
        'tenant_id':  tenant_id,
        'session_id': session_id,
    })
    return result.deleted_count


def reset_tenant(tenant_id: str) -> int:
    """Borra todas las conversaciones y fichas de un tenant. Devuelve cuántos mensajes borró."""
    col(MEMORY_COLLECTION).delete_many({'tenant_id': tenant_id})
    result = col(COLLECTION).delete_many({'tenant_id': tenant_id})
    return result.deleted_count


def list_session_ids(tenant_id: str) -> list:
    """Devuelve los session_id que tienen historial para un tenant."""
    return list(col(COLLECTION).distinct('session_id', {'tenant_id': tenant_id}))


def reset_sessions(tenant_id: str, session_ids) -> int:
    """Borra varias conversaciones del tenant. Devuelve cuántos docs borró."""
    session_ids = list(session_ids)
    if not session_ids:
        return 0
    col(MEMORY_COLLECTION).delete_many({'tenant_id': tenant_id, '_id': {'$in': session_ids}})
    result = col(COLLECTION).delete_many({
        'tenant_id':  tenant_id,
        'session_id': {'$in': session_ids},
    })
    return result.deleted_count


PAUSE_COLLECTION = 'chat_pauses'


def _active_pauses(tenant_id: str) -> dict:
    """Filtro de pausas vigentes: las fijas (sin paused_until) y las que no vencen aún."""
    return {
        'tenant_id': tenant_id,
        '$or': [{'paused_until': None}, {'paused_until': {'$gt': _now()}}],
    }


def pause_contact(tenant_id: str, phone: str, display_phone: str = '',
                  linked_phone: str = '', minutes: int = None) -> bool:
    """
    Pausa el bot para un contacto (el negocio responde manualmente).

    `linked_phone` permite relacionar un identificador opaco (nombre o LID)
    con el teléfono escrito en el comando, para poder reactivarlo después con
    `#start <teléfono>`.

    Con `minutes` la pausa vence sola; sin él dura hasta reactivar al contacto.

    Devuelve True si el contacto no estaba pausado antes.
    """
    fields = {
        'tenant_id':     tenant_id,
        'phone':         phone,
        'display_phone': display_phone or phone,
        'paused_at':     _now(),
        'paused_until':  _now() + timedelta(minutes=minutes) if minutes else None,
    }
    if linked_phone:
        fields['linked_phone'] = linked_phone
    result = col(PAUSE_COLLECTION).update_one(
        {'tenant_id': tenant_id, 'phone': phone},
        {'$set': fields},
        upsert=True,
    )
    return result.upserted_id is not None


def resume_contact(tenant_id: str, phone: str) -> bool:
    """
    Reactiva el bot para un contacto. Borra tanto la pausa guardada con ese
    teléfono como las pausas de identificadores (LID/nombre) ligadas a él.
    Devuelve True si había algo pausado.
    """
    result = col(PAUSE_COLLECTION).delete_many({
        'tenant_id': tenant_id,
        '$or': [
            {'phone': phone},
            {'linked_phone': phone},
        ],
    })
    return result.deleted_count > 0


def is_contact_paused(tenant_id: str, phone: str) -> bool:
    if not phone:
        return False
    return col(PAUSE_COLLECTION).find_one({
        **_active_pauses(tenant_id),
        'phone': phone,
    }) is not None


def list_paused_contacts(tenant_id: str) -> list:
    cursor = (
        col(PAUSE_COLLECTION)
        .find(_active_pauses(tenant_id))
        .sort('paused_at', -1)
    )
    return list(cursor)


def _contact_key(value: str) -> str:
    """
    Misma clave de contacto que usa views: teléfono normalizado a dígitos
    (chilenos: últimos 9) o, si no trae dígitos, el texto normalizado.
    """
    digits = re.sub(r'\D', '', value or '')
    if digits.startswith('56') and len(digits) > 9:
        digits = digits[-9:]
    return digits or _normalize_text(value or '')


def list_tenant_contacts(tenant_id: str, limit: int = 200) -> list:
    """
    Contactos del tenant: agrupa las conversaciones por session_id (una clave
    por contacto) y devuelve el registro más reciente de cada uno, con la
    cantidad de mensajes, si despidió lead y si el bot está pausado.
    """
    pipeline = [
        {'$match': {'tenant_id': tenant_id}},
        {'$sort': {'created_at': -1}},
        {'$group': {
            '_id':           '$session_id',
            'sender_phone':  {'$first': '$sender_phone'},
            'sender_name':   {'$first': '$sender_name'},
            'last_message':  {'$first': '$text_content'},
            'is_lead':       {'$max':   '$is_lead'},
            'message_count': {'$sum':   1},
            'last_activity': {'$first': '$created_at'},
        }},
        {'$sort': {'last_activity': -1}},
        {'$limit': limit},
    ]

    paused_keys = {}  # clave -> vencimiento (None = pausa fija, que manda sobre la temporal)
    for doc in list_paused_contacts(tenant_id):
        for field in ('phone', 'linked_phone'):
            key = doc.get(field)
            if key:
                until = doc.get('paused_until')
                paused_keys[key] = until and paused_keys.get(key, until)

    contacts = []
    for doc in col(COLLECTION).aggregate(pipeline, allowDiskUse=True):
        key = _contact_key(str(doc.get('sender_phone') or doc.get('sender_name') or ''))
        contact = {
            'session_id':    str(doc.get('_id', '')),
            'sender_phone':  doc.get('sender_phone', ''),
            'sender_name':   doc.get('sender_name', ''),
            'last_message':  doc.get('last_message', ''),
            'is_lead':       bool(doc.get('is_lead')),
            'message_count': doc.get('message_count', 0),
            'last_activity': doc.get('last_activity'),
            'paused':        bool(key) and key in paused_keys,
            'paused_until':  paused_keys.get(key),
        }
        contacts.append(contact)
    return contacts


ECHO_COLLECTION = 'bot_outgoing_echoes'


def _normalize_text(text: str) -> str:
    return ' '.join((text or '').split()).strip().casefold()


def _echo_key(tenant_id: str, text: str) -> str:
    seed = f'{tenant_id}|{_normalize_text(text)}'
    return hashlib.sha256(seed.encode('utf-8')).hexdigest()


def remember_outgoing(tenant_id: str, session_id: str, text: str) -> None:
    """
    Recuerda una respuesta que envió el bot (incluidos los comandos, que no se
    guardan como interacciones) para poder reconocer su eco cuando la app la
    reenvía como si fuera un mensaje entrante.
    """
    if not _normalize_text(text):
        return
    key = _echo_key(tenant_id, text)
    col(ECHO_COLLECTION).update_one(
        {'_id': key},
        {'$set': {
            'tenant_id':  tenant_id,
            'session_id': session_id,
            'text':       _normalize_text(text),
            'created_at': _now(),
        }},
        upsert=True,
    )


def is_recent_outgoing(tenant_id: str, text: str,
                       window_seconds: int) -> bool:
    """True si ese texto lo envió el bot hace menos de `window_seconds`."""
    if not _normalize_text(text):
        return False
    since = _now() - timedelta(seconds=window_seconds)
    return col(ECHO_COLLECTION).find_one({
        '_id':        _echo_key(tenant_id, text),
        'tenant_id':  tenant_id,
        'created_at': {'$gte': since},
    }) is not None


def find_by_message_id(tenant_id: str, message_id: str) -> Optional[dict]:
    """Busca una interacción ya procesada con el mismo ID de WhatsApp."""
    if not message_id:
        return None
    return col(COLLECTION).find_one({
        'tenant_id':  tenant_id,
        'message_id': message_id,
    })


def find_recent_by_text(session_id: str, text_content: str,
                        window_seconds: int) -> Optional[dict]:
    """Mensaje idéntico ya respondido dentro de la ventana anti-duplicados."""
    since = _now() - timedelta(seconds=window_seconds)
    return col(COLLECTION).find_one(
        {
            'session_id':   session_id,
            'text_content': text_content,
            'bot_response': {'$nin': ['', None]},
            'updated_at':   {'$gte': since},
        },
        sort=[('updated_at', -1)],
    )


def count_recent_messages(session_id: str, minutes: int) -> int:
    """Mensajes guardados de una conversación en los últimos `minutes` minutos."""
    return col(COLLECTION).count_documents({
        'session_id': session_id,
        'created_at': {'$gte': _now() - timedelta(minutes=minutes)},
    })


def find_last_bot_response(session_id: str,
                           window_seconds: int) -> Optional[dict]:
    """Última respuesta del bot en la sesión (para detectar el auto-eco)."""
    since = _now() - timedelta(seconds=window_seconds)
    return col(COLLECTION).find_one(
        {
            'session_id':   session_id,
            'bot_response': {'$nin': ['', None]},
            'updated_at':   {'$gte': since},
        },
        sort=[('updated_at', -1)],
    )


def find_recent_bot_response(tenant_id: str, text_content: str,
                             window_seconds: int) -> Optional[dict]:
    """
    Busca el texto exacto entre las respuestas recientes del bot del tenant.
    Sirve cuando la app reenvía el mensaje del bot con otro número de contacto
    (por ejemplo, el del negocio) y cambia la sesión.
    """
    since = _now() - timedelta(seconds=window_seconds)
    return col(COLLECTION).find_one(
        {
            'tenant_id':    tenant_id,
            'bot_response': text_content,
            'updated_at':   {'$gte': since},
        },
        sort=[('updated_at', -1)],
    )


def update_bot_response(
    interaction_id: str,
    response: str,
    is_lead: bool = False,
    wants_call: bool = False,
    interview_complete: bool = False,
    handoff: bool = False,
    agent_actions: list = None,
):
    col(COLLECTION).update_one(
        {'_id': interaction_id},
        {'$set': {
            'bot_response': response,
            'is_lead':      is_lead,
            'wants_call':   wants_call,
            'interview_complete': interview_complete,
            'handoff':      handoff,
            'agent_actions': agent_actions or [],
            'status':       'lead_captured' if is_lead else 'responded',
            'updated_at':   _now(),
        }}
    )


LEAD_STATUSES = ('lead_captured', 'contacted', 'in_progress', 'closed', 'lost')
TZ_NAME = 'America/Santiago'


def build_dashboard(days: int, since_local_date, raw: dict, paused_now: int) -> dict:
    """
    Arma la respuesta del dashboard desde los conteos crudos (sin Mongo):
    rellena con 0 los días sin actividad y calcula la conversión.
    `since_local_date` es el primer día del rango (date en America/Santiago).
    """
    msgs = {d['_id']: d['n'] for d in raw.get('daily_messages', [])}
    leads = {d['_id']: d['n'] for d in raw.get('daily_leads', [])}
    daily = []
    for i in range(days):
        key = (since_local_date + timedelta(days=i)).isoformat()
        daily.append({'date': key, 'messages': msgs.get(key, 0), 'leads': leads.get(key, 0)})

    by_status = {s: 0 for s in LEAD_STATUSES}
    for d in raw.get('lead_status', []):
        if d['_id'] in by_status:
            by_status[d['_id']] = d['n']

    def count(name):
        rows = raw.get(name) or []
        return rows[0]['n'] if rows else 0

    conversations = count('conversations')
    lead_count = count('leads')
    return {
        'days': days,
        'totals': {
            'messages': count('messages'),
            'conversations': conversations,
            'leads': lead_count,
            'calls_requested': count('calls'),
            'handoffs': count('handoffs'),
            'paused_now': paused_now,
            'conversion_rate': round(lead_count / conversations, 3) if conversations else 0.0,
        },
        'leads_by_status': by_status,
        'daily': daily,
    }


def dashboard_stats(tenant_id: str, days: int) -> dict:
    """Métricas del tenant en los últimos `days` días (un solo $facet)."""
    from zoneinfo import ZoneInfo
    tz = ZoneInfo(TZ_NAME)
    # Rango = hoy y los days-1 días anteriores (hora de Chile), desde las 00:00 local
    first_day = datetime.now(tz).date() - timedelta(days=days - 1)
    since = datetime(first_day.year, first_day.month, first_day.day, tzinfo=tz)
    day = {'$dateToString': {'format': '%Y-%m-%d', 'date': '$created_at', 'timezone': TZ_NAME}}

    def distinct_sessions(match):
        return [{'$match': match}, {'$group': {'_id': '$session_id'}}, {'$count': 'n'}]

    pipeline = [
        {'$match': {'tenant_id': tenant_id, 'created_at': {'$gte': since}}},
        {'$facet': {
            'messages':      [{'$count': 'n'}],
            'conversations': [{'$group': {'_id': '$session_id'}}, {'$count': 'n'}],
            'leads':         distinct_sessions({'is_lead': True}),
            'calls':         distinct_sessions({'wants_call': True}),
            'handoffs':      [{'$match': {'handoff': True}}, {'$count': 'n'}],
            'daily_messages': [{'$group': {'_id': day, 'n': {'$sum': 1}}}],
            'daily_leads': [
                {'$match': {'is_lead': True}},
                {'$group': {'_id': {'d': day, 's': '$session_id'}}},
                {'$group': {'_id': '$_id.d', 'n': {'$sum': 1}}},
            ],
            # status del documento lead más reciente de cada sesión
            'lead_status': [
                {'$match': {'is_lead': True}},
                {'$sort': {'created_at': -1}},
                {'$group': {'_id': '$session_id', 'status': {'$first': '$status'}}},
                {'$group': {'_id': '$status', 'n': {'$sum': 1}}},
            ],
        }},
    ]
    result = list(col(COLLECTION).aggregate(pipeline, allowDiskUse=True))
    raw = result[0] if result else {}
    paused_now = col(PAUSE_COLLECTION).count_documents(_active_pauses(tenant_id))
    return build_dashboard(days, first_day, raw, paused_now)


# Cómo se reconoce cada tipo. Las marcas cubren lo anterior a agent_actions y el bot básico.
AGENT_FILTERS = {
    'llamada':      {'$or': [{'agent_actions.kind': 'llamada'}, {'wants_call': True}]},
    'cita':         {'agent_actions.kind': 'cita'},
    'recordatorio': {'agent_actions.kind': 'recordatorio'},
    'lead':         {'$or': [{'agent_actions.kind': 'lead'}, {'lead_data': {'$exists': True}}]},
    'derivacion':   {'$or': [{'agent_actions.kind': 'derivacion'}, {'handoff': True}]},
    'mensaje':      {'bot_response': {'$nin': ['', None]}},
}


def _doc_actions(doc: dict) -> list:
    actions = [
        {'kind': a['kind'], 'arguments': json.loads(a['arguments']) or {}}
        for a in doc.get('agent_actions') or []
    ]
    kinds = {a['kind'] for a in actions}
    for kind, found, arguments in (
        ('lead', 'lead_data' in doc, doc.get('lead_data')),
        ('llamada', doc.get('wants_call'), None),
        ('derivacion', doc.get('handoff'), None),
    ):
        if found and kind not in kinds:
            actions.append({'kind': kind, 'arguments': arguments or {}})
    return actions


def agent_activity(tenant_id: str, days: int, kind: str = 'mensaje', limit: int = 100) -> dict:
    """Lo que hizo el bot en los últimos `days` días: conteo por tipo y lo más reciente de `kind`."""
    period = {'tenant_id': tenant_id, 'created_at': {'$gte': _now() - timedelta(days=days)}}
    facets = list(col(COLLECTION).aggregate([
        {'$match': period},
        {'$facet': {k: [{'$match': f}, {'$count': 'n'}] for k, f in AGENT_FILTERS.items()}},
    ]))
    raw = facets[0] if facets else {}
    cursor = (
        col(COLLECTION)
        .find({**period, **AGENT_FILTERS[kind]})
        .sort('created_at', -1)
        .limit(limit)
    )
    return {
        'counts': {k: raw[k][0]['n'] if raw.get(k) else 0 for k in AGENT_FILTERS},
        'results': [{
            'id':           str(doc['_id']),
            'session_id':   doc.get('session_id', ''),
            'sender_name':  doc.get('sender_name', ''),
            'sender_phone': doc.get('sender_phone', ''),
            'message':      doc.get('text_content', ''),
            'reply':        doc.get('bot_response', ''),
            'created_at':   doc['created_at'].isoformat(),
            'actions':      _doc_actions(doc),
        } for doc in cursor],
    }


def set_lead_data(interaction_id: str, data: dict):
    """Guarda los datos del lead que reunió el agente y marca la interacción."""
    col(COLLECTION).update_one(
        {'_id': interaction_id},
        {'$set': {'lead_data': data, 'is_lead': True, 'updated_at': _now()}}
    )


def update_transcription(interaction_id: str, text: str, confidence: float):
    col(COLLECTION).update_one(
        {'_id': interaction_id},
        {'$set': {
            'audio.transcription':            text,
            'audio.transcription_confidence': confidence,
            'audio.processed_at':             _now(),
            'text_content':                   text,
            'status':                         'transcribed',
            'updated_at':                     _now(),
        }}
    )


def list_leads(tenant_id: str, platform: str = None, page: int = 1, page_size: int = 20) -> list:
    query = {'tenant_id': tenant_id, 'is_lead': True}
    if platform:
        query['platform'] = platform

    cursor = (
        col(COLLECTION)
        .find(query, {'bot_response': 0})
        .sort('created_at', -1)
        .skip((page - 1) * page_size)
        .limit(page_size)
    )
    return list(cursor)


def get_session_history(session_id: str, limit: int = 10) -> list:
    """Últimos N mensajes de una sesión — contexto para Groq."""
    cursor = (
        col(COLLECTION)
        .find({'session_id': session_id, 'context_reset': {'$ne': True}}, {'_id': 0, 'text_content': 1, 'bot_response': 1, 'created_at': 1})
        .sort('created_at', -1)
        .limit(limit)
    )
    return list(reversed(list(cursor)))


def list_session_messages(tenant_id: str, session_id: str, limit: int = 200) -> list:
    """Últimos N mensajes de un contacto del tenant, del más antiguo al más nuevo."""
    cursor = (
        col(COLLECTION)
        .find(
            {'tenant_id': tenant_id, 'session_id': session_id},
            {'text_content': 1, 'bot_response': 1, 'message_type': 1,
             'created_at': 1, 'context_reset': 1},
        )
        .sort('created_at', -1)
        .limit(limit)
    )
    return list(reversed(list(cursor)))


def reset_context(tenant_id: str, session_id: str) -> bool:
    """
    El bot olvida lo conversado y su ficha, sin borrar mensajes ni leads (a diferencia
    de reset_session). Devuelve False si el tenant no tiene esa conversación.
    """
    col(MEMORY_COLLECTION).delete_one({'_id': session_id, 'tenant_id': tenant_id})
    result = col(COLLECTION).update_many(
        {'tenant_id': tenant_id, 'session_id': session_id},
        {'$set': {'context_reset': True}},
    )
    return result.matched_count > 0


def save_webhook_event(payload: dict) -> None:
    """Guarda el evento crudo del webhook de Meta (TTL de 30 días por índice)."""
    col('webhook_events').insert_one({
        'received_at': datetime.now(timezone.utc),
        'source': 'meta',
        'object': payload.get('object'),
        'payload': payload,
    })

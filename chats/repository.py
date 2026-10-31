# chats/repository.py
from datetime import datetime, timezone
from typing import Optional
import uuid
from core.mongo import col

COLLECTION = 'chat_interactions'


def _now():
    return datetime.now(timezone.utc)


def create_interaction(data: dict) -> str:
    """Inserta una interacción nueva y devuelve su ID."""
    doc = {
        '_id':          str(uuid.uuid4()),
        'tenant_id':    data['tenant_id'],
        'session_id':   data['session_id'],
        'message_type': data.get('message_type', 'text'),   # text | audio | mixed
        'platform':     data.get('platform', 'api'),
        'sender_phone': data.get('sender_phone', ''),
        'sender_name':  data.get('sender_name', ''),
        'text_content': data.get('text_content', ''),
        'audio':        data.get('audio'),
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


def update_bot_response(
    interaction_id: str,
    response: str,
    is_lead: bool = False,
    wants_call: bool = False,
    interview_complete: bool = False,
):
    col(COLLECTION).update_one(
        {'_id': interaction_id},
        {'$set': {
            'bot_response': response,
            'is_lead':      is_lead,
            'wants_call':   wants_call,
            'interview_complete': interview_complete,
            'status':       'lead_captured' if is_lead else 'responded',
            'updated_at':   _now(),
        }}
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
        .find({'session_id': session_id}, {'_id': 0, 'text_content': 1, 'bot_response': 1, 'created_at': 1})
        .sort('created_at', -1)
        .limit(limit)
    )
    return list(reversed(list(cursor)))
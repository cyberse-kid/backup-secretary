# chats/groq_service.py
from groq import Groq
from django.conf import settings
from .repository import get_session_history

_client = Groq(api_key=settings.GROQ_API_KEY)

SYSTEM_PROMPT = """
Eres un asistente de ventas profesional y amigable.
Tu objetivo es entender la necesidad del cliente, resolver dudas
sobre productos/servicios y capturar su interés para que el equipo
de ventas haga seguimiento.

Reglas:
- Responde siempre en el idioma del cliente.
- Sé conciso (máximo 3 oraciones por respuesta).
- Si el cliente pregunta precio, disponibilidad o quiere comprar,
  responde con entusiasmo y pide sus datos de contacto.
- Nunca inventes precios ni prometas cosas que no puedes confirmar.
"""

LEAD_KEYWORDS = [
    'precio', 'costo', 'cuánto', 'cuanto', 'comprar', 'contratar',
    'cotización', 'cotizacion', 'disponible', 'quiero', 'necesito',
    'interesado', 'presupuesto', 'oferta', 'pagar',
]


def _build_messages(session_id: str, new_message: str) -> list:
    """Construye el historial de conversación para enviar a Groq."""
    history = get_session_history(session_id, limit=10)

    messages = [{'role': 'system', 'content': SYSTEM_PROMPT}]

    for item in history:
        if item.get('text_content'):
            messages.append({'role': 'user',      'content': item['text_content']})
        if item.get('bot_response'):
            messages.append({'role': 'assistant', 'content': item['bot_response']})

    messages.append({'role': 'user', 'content': new_message})
    return messages


def is_lead(text: str) -> bool:
    text_lower = text.lower()
    return any(kw in text_lower for kw in LEAD_KEYWORDS)


def get_response(session_id: str, user_message: str) -> dict:
    """
    Llama a Groq con el historial de sesión y devuelve:
        { 'response': str, 'is_lead': bool }
    """
    messages = _build_messages(session_id, user_message)

    completion = _client.chat.completions.create(
        model=settings.GROQ_MODEL,
        messages=messages,
        max_tokens=300,
        temperature=0.7,
    )

    response_text = completion.choices[0].message.content.strip()
    lead_detected = is_lead(user_message) or is_lead(response_text)

    return {
        'response': response_text,
        'is_lead':  lead_detected,
    }
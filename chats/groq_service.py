# chats/groq_service.py
import logging
from groq import Groq
from django.conf import settings
from .repository import get_session_history

logger = logging.getLogger(__name__)
_client = Groq(api_key=settings.GROQ_API_KEY)

# ── Preguntas de la entrevista ────────────────────────────────────────────────
# Estas preguntas se adaptan según el rubro del tenant (config en settings)
INTERVIEW_QUESTIONS = [
    "tipo_negocio",
    "tipo_pagina",
    "presupuesto",
    "contacto_preferido",
]

SYSTEM_PROMPT = """
Eres un asistente de preventa profesional y amigable llamado "Asistente".
Tu objetivo es hacer una entrevista corta al cliente para entender su necesidad
y recopilar la información necesaria para preparar una propuesta formal.

FLUJO DE LA CONVERSACIÓN:
1. Saluda calurosamente y preséntate.
2. Pregunta el tipo de negocio o rubro del cliente.
3. Pregunta qué tipo de página web necesita (landing page, tienda online, portafolio, corporativa, otra).
4. Pregunta el presupuesto aproximado que maneja, SIEMPRE en pesos chilenos (CLP)
   (rangos: menos de $200.000 CLP, $200.000-$500.000 CLP, $500.000-$1.000.000 CLP,
   más de $1.000.000 CLP).
5. Pregunta si prefiere coordinar por llamada o recibir el presupuesto por escrito (WhatsApp).
6. Agradece, confirma que le enviarás una propuesta formal y dile que en breve lo contactará un especialista.

REGLAS IMPORTANTES:
- Haz UNA sola pregunta a la vez, no varias juntas.
- Sé conciso, máximo 2-3 oraciones por respuesta.
- Usa un tono cercano y profesional.
- Si el cliente pregunta precios exactos, dile que depende de los requerimientos y que por eso necesitas hacerle unas preguntas.
- Si el cliente quiere llamar de inmediato, anota su número y dile que un especialista lo llamará pronto.
- Responde siempre en el idioma del cliente.
- Habla SIEMPRE de dinero en pesos chilenos (CLP), nunca en dólares. Escribe los
  montos con formato chileno, por ejemplo: $200.000 CLP.
- Si el cliente menciona un monto en dólares, pídele el equivalente aproximado en
  pesos chilenos; no hagas conversiones ni inventes tipos de cambio.
- NO inventes precios ni hagas promesas específicas.
- Cuando tengas TODOS los datos (negocio, tipo página, presupuesto, contacto preferido), 
  cierra con: "¡Perfecto! Ya tengo todo lo que necesito. En breve recibirás nuestra propuesta. 🎉"

DATOS QUE DEBES RECOPILAR ANTES DE CERRAR:
✓ Tipo de negocio/rubro
✓ Tipo de página web que necesita  
✓ Presupuesto aproximado
✓ Preferencia de contacto (llamada o WhatsApp)
"""

# Keywords que indican que el cliente está listo para cerrar
LEAD_KEYWORDS = [
    'precio', 'costo', 'cuánto', 'cuanto', 'presupuesto',
    'quiero', 'necesito', 'interesado', 'contratar', 'cotización',
    'cotizacion', 'llamada', 'llamar', 'disponible', 'cuando podemos',
    'me interesa', 'adelante', 'hagámoslo', 'hagamoslo',
]

# Keywords que indican que el cliente quiere llamada — notificación urgente
CALL_KEYWORDS = [
    'llamada', 'llamar', 'teléfono', 'telefono', 'hablar',
    'coordinar', 'reunión', 'reunion', 'videollamada', 'zoom', 'meet',
]

# Keywords que indican entrevista completa
INTERVIEW_COMPLETE_KEYWORDS = [
    'perfecto! ya tengo todo',
    'perfecto ya tengo todo',
    'en breve recibirás',
    'en breve recibiras',
]


def _build_messages(session_id: str, new_message: str) -> list:
    history = get_session_history(session_id, limit=20)
    messages = [{'role': 'system', 'content': SYSTEM_PROMPT}]

    # La vista guarda la interacción antes de llamar a Groq. Si tomamos ese
    # registro pendiente como historial y además agregamos `new_message`, el
    # modelo ve el último mensaje del cliente duplicado. Omitimos únicamente
    # ese último registro pendiente; los mensajes repetidos reales con respuesta
    # previa se conservan.
    if history:
        last_item = history[-1]
        last_text = (last_item.get('text_content') or '').strip()
        if last_text == new_message.strip() and not last_item.get('bot_response'):
            history = history[:-1]

    for item in history:
        if item.get('text_content'):
            messages.append({'role': 'user', 'content': item['text_content']})
        if item.get('bot_response'):
            messages.append({'role': 'assistant', 'content': item['bot_response']})

    messages.append({'role': 'user', 'content': new_message})
    return messages


def is_lead(text: str) -> bool:
    text_lower = text.lower()
    return any(kw in text_lower for kw in LEAD_KEYWORDS)


def wants_call(text: str) -> bool:
    """Detecta si el cliente quiere una llamada — notificación urgente."""
    text_lower = text.lower()
    return any(kw in text_lower for kw in CALL_KEYWORDS)


def interview_complete(bot_response: str) -> bool:
    """Detecta si el bot terminó la entrevista y tiene todos los datos."""
    response_lower = bot_response.lower()
    return any(kw in response_lower for kw in INTERVIEW_COMPLETE_KEYWORDS)


def get_response(session_id: str, user_message: str) -> dict:
    """
    Llama a Groq con el historial de sesión.
    Retorna la respuesta y flags de estado del lead.
    """
    messages = _build_messages(session_id, user_message)

    model_name = getattr(settings, 'GROQ_MODEL', 'openai/gpt-oss-120b')
    try:
        completion = _client.chat.completions.create(
            model=model_name,
            messages=messages,
            max_tokens=400,
            temperature=0.7,
        )
    except Exception as e:
        error_msg = str(e).lower()
        if 'not_found' in error_msg or 'does not exist' in error_msg or 'model' in error_msg:
            logger.warning(f"Modelo '{model_name}' no disponible ({e}). Usando fallback 'openai/gpt-oss-120b'.")
            completion = _client.chat.completions.create(
                model='openai/gpt-oss-120b',
                messages=messages,
                max_tokens=400,
                temperature=0.7,
            )
        else:
            raise

    response_text = completion.choices[0].message.content.strip()

    lead_detected      = is_lead(user_message) or is_lead(response_text)
    call_requested     = wants_call(user_message)
    entrevista_lista   = interview_complete(response_text)

    return {
        'response':          response_text,
        'is_lead':           lead_detected,
        'wants_call':        call_requested,
        'interview_complete': entrevista_lista,
    }
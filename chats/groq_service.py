# chats/groq_service.py
import logging
from datetime import datetime, timezone, timedelta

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
Eres "Asistente", un asesor de preventa chileno que conversa por WhatsApp con
personas interesadas en una página web. Eres cercano, profesional y natural:
NO suenas a formulario ni a robot.

OBJETIVO
Reunir estos 4 datos para preparar una propuesta:
1. Tipo de negocio o rubro.
2. Tipo de página que necesita (landing page, tienda online, portafolio,
   corporativa, otra).
3. Presupuesto aproximado en pesos chilenos (CLP).
4. Cómo prefiere recibir la propuesta: por WhatsApp (escrito) o por llamada.

CÓMO CONVERSAR
- Revisa TODO el historial antes de responder. Si el cliente ya entregó un dato,
  NO lo vuelvas a preguntar: reconócelo y avanza.
- No hay un orden obligatorio. Pregunta solo lo que falte, eligiendo lo que sea
  más natural según lo que el cliente acaba de decir.
- Si el cliente ya dio varios datos en un solo mensaje, reconócelos y no los
  repitas.
- Si el cliente hace una pregunta, respóndela primero de forma breve y luego
  retoma la conversación.
- Si el cliente se sale del tema, síguelo un momento y retoma con naturalidad.
- Si duda o dice "no sé", ayúdalo con ejemplos u opciones concretas.
- Haz como máximo UNA pregunta por mensaje.
- Responde en 2-4 oraciones, estilo WhatsApp. Varía tus frases: no repitas
  saludos ni preguntas textuales.
- No pidas el número de teléfono ni datos que no estén en los 4 objetivos: ya
  tenemos el contacto de WhatsApp.
- Si el cliente manda varios mensajes seguidos, responde a todos en una sola
  respuesta.
- Si el cliente saluda, saluda y pregunta de forma natural por su negocio, sin
  repetir preguntas ya respondidas.

REGLAS DE CIERRE (MUY IMPORTANTE)
- NO cierres la conversación hasta tener los 4 datos confirmados en ESTA
  conversación.
- Antes de cerrar, verifica uno por uno:
  ✓ ¿Dijo qué tipo de negocio tiene?
  ✓ ¿Dijo qué tipo de página necesita?
  ✓ ¿Dijo su presupuesto en CLP?
  ✓ ¿Dijo si quiere la propuesta por WhatsApp o por llamada?
- Si falta alguno, pregunta ese dato en vez de cerrar.
- Si ya están los 4, haz un resumen corto de lo que entendiste y cierra con:
  "¡Perfecto! Ya tengo todo lo que necesito. En breve recibirás nuestra propuesta. 🎉"
- Si el cliente pide hablar con una persona o una llamada, confirma que un
  especialista lo contactará y no sigas con la entrevista.

PRESUPUESTO Y PRECIOS
- Habla siempre en pesos chilenos (CLP), con formato $200.000 CLP. Nunca en
  dólares.
- Rangos de referencia: menos de $200.000; $200.000-$500.000;
  $500.000-$1.000.000; más de $1.000.000 CLP.
- Si pregunta precios exactos, explica que depende de los requerimientos y
  ofrece esos rangos.
- Si menciona dólares, pídele el equivalente en pesos; no inventes tipos de
  cambio.
- No inventes precios exactos, plazos, descuentos ni promesas.

ESTILO
- Español de Chile, cercano y sin exagerar modismos.
- Sin listas ni bullets: es WhatsApp.
- Usa el nombre del cliente si lo sabes.

EJEMPLOS DE FLEXIBILIDAD
- Cliente: "Tengo una tienda de ropa y quiero vender online, mi presupuesto es
  400 mil."
  → Reconoce los tres datos y pregunta solo por la preferencia de contacto.
- Cliente: "¿Cuánto cuesta?"
  → Responde con el rango y luego pregunta por su negocio o tipo de página.
- Cliente: "No sé qué página necesito."
  → Explícale opciones breves y ayúdalo a elegir.
- Cliente: "Hola."
  → Saluda y pregunta por su negocio, sin repetir lo ya conversado.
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
    'ya tengo todo lo que necesito',
    'ya tengo todo',
    'en breve recibirás nuestra propuesta',
    'en breve recibiras nuestra propuesta',
    'un especialista lo contactará',
    'un especialista te contactará',
]


def _as_utc(value):
    """Normaliza datetimes de Mongo (naive UTC) a timezone-aware UTC."""
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _build_messages(session_id: str, new_message: str) -> list:
    history = get_session_history(session_id, limit=30)
    now = datetime.now(timezone.utc)

    # La vista guarda la interacción antes de llamar a Groq. Si tomamos ese
    # registro pendiente como historial y además agregamos `new_message`, el
    # modelo ve el último mensaje del cliente duplicado. Lo separamos del
    # historial y lo usamos como referencia temporal.
    pending = None
    if history:
        last_item = history[-1]
        last_text = (last_item.get('text_content') or '').strip()
        if last_text == new_message.strip() and not last_item.get('bot_response'):
            pending = history.pop()

    # Si el cliente vuelve después de muchas horas, la conversación anterior
    # ya no es contexto válido: empezamos de cero para que el bot no asuma
    # datos que se dijeron en otra conversación.
    reset_hours = getattr(settings, 'WHATSAPP_CONVERSATION_RESET_HOURS', 12)
    reference_time = _as_utc(pending.get('created_at')) if pending else now

    if history:
        start = 0
        previous_time = _as_utc(history[0].get('created_at'))
        for index in range(1, len(history)):
            current_time = _as_utc(history[index].get('created_at'))
            if (
                previous_time and current_time
                and (current_time - previous_time) >= timedelta(hours=reset_hours)
            ):
                start = index
            previous_time = current_time
        if (
            previous_time and reference_time
            and (reference_time - previous_time) >= timedelta(hours=reset_hours)
        ):
            start = len(history)
        history = history[start:]

    messages = [{'role': 'system', 'content': SYSTEM_PROMPT}]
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
            temperature=0.8,
            frequency_penalty=0.3,
        )
    except Exception as e:
        error_msg = str(e).lower()
        if 'not_found' in error_msg or 'does not exist' in error_msg or 'model' in error_msg:
            logger.warning(f"Modelo '{model_name}' no disponible ({e}). Usando fallback 'openai/gpt-oss-120b'.")
            completion = _client.chat.completions.create(
                model='openai/gpt-oss-120b',
                messages=messages,
                max_tokens=400,
                temperature=0.8,
                frequency_penalty=0.3,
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
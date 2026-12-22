# chats/agent_tools.py
# Herramientas (tool calling) del agente de WhatsApp: definiciones para Groq y
# sus ejecutores. Cada ejecutor recibe (context, args) y devuelve un dict
# pequeño; nunca lanza. Los flags is_lead/wants_call/interview_complete/handoff
# que devuelven los usa groq_service para armar el resultado final.
import json
import logging
from functools import partial

from .repository import remember_contact, set_lead_data

logger = logging.getLogger(__name__)

TIPOS_PAGINA = ['landing', 'tienda', 'portafolio', 'corporativa', 'otra']
MAX_FACT_CHARS = 160
LEAD_FIELDS = ['rubro', 'tipo_pagina', 'presupuesto', 'preferencia_contacto']

TOOLS = [
    {
        'type': 'function',
        'function': {
            'name': 'registrar_lead',
            'description': (
                'Guarda los datos del cliente interesado. Llámala apenas tengas '
                'algún dato y vuelve a llamarla cuando tengas más.'
            ),
            'parameters': {
                'type': 'object',
                'properties': {
                    'rubro': {'type': 'string', 'description': 'Tipo de negocio o rubro'},
                    'tipo_pagina': {'type': 'string', 'enum': TIPOS_PAGINA},
                    'presupuesto': {'type': 'string', 'description': 'Presupuesto aproximado en CLP'},
                    'preferencia_contacto': {'type': 'string', 'enum': ['whatsapp', 'llamada']},
                    # Aquí y no solo en recordar_dato: el modelo suele usar una herramienta por turno.
                    'otros_datos': {
                        'type': 'string',
                        'description': (
                            'Todo lo demás útil que dijo en este mensaje, en una frase: nombre, comuna, '
                            'horario en que puede, preferencias. Ej: "Se llama Carla, contesta en la tarde"'
                        ),
                    },
                },
                'required': ['rubro'],
            },
        },
    },
    {
        'type': 'function',
        'function': {
            'name': 'solicitar_llamada',
            'description': 'El cliente pide que lo llamen o quiere coordinar una llamada.',
            'parameters': {
                'type': 'object',
                'properties': {'motivo': {'type': 'string'}},
                'required': [],
            },
        },
    },
    {
        'type': 'function',
        'function': {
            'name': 'derivar_a_humano',
            'description': (
                'Pasa la conversación a una persona del equipo y pausa el bot. '
                'Úsala si el cliente pide hablar con una persona, está molesto '
                'o el tema escapa de lo que puedes resolver.'
            ),
            'parameters': {
                'type': 'object',
                'properties': {'motivo': {'type': 'string'}},
                'required': [],
            },
        },
    },
    {
        'type': 'function',
        'function': {
            'name': 'consultar_info_negocio',
            'description': (
                'Obtiene la información oficial del negocio (servicios, precios, '
                'horarios, etc.). Úsala antes de responder sobre eso.'
            ),
            'parameters': {
                'type': 'object',
                'properties': {'tema': {'type': 'string'}},
                'required': [],
            },
        },
    },
    {
        'type': 'function',
        'function': {
            'name': 'recordar_dato',
            'description': (
                'Guarda en la ficha del cliente un dato que servirá si vuelve en semanas: su nombre, '
                'su negocio, lo que prefiere, en qué quedaron. No guardes salud, claves ni datos bancarios.'
            ),
            'parameters': {
                'type': 'object',
                'properties': {'dato': {
                    'type': 'string',
                    'description': 'Una frase corta y completa, por ejemplo: "Se llama Carla y tiene una peluquería"',
                }},
                'required': ['dato'],
            },
        },
    },
]


def _fact(value) -> str:
    return ' '.join(str(value or '').split())[:MAX_FACT_CHARS]


def _registrar_lead(ctx, args, dry=False):
    rubro = str(args.get('rubro') or '').strip()
    if not rubro:
        return {'error': 'rubro es requerido'}
    tipo = str(args.get('tipo_pagina') or '').strip().lower()
    if tipo and tipo not in TIPOS_PAGINA:
        return {'error': f'tipo_pagina debe ser uno de {TIPOS_PAGINA}'}
    pref = str(args.get('preferencia_contacto') or '').strip().lower()
    if pref and pref not in ('whatsapp', 'llamada'):
        return {'error': 'preferencia_contacto debe ser whatsapp o llamada'}
    data = {
        'rubro': rubro,
        'tipo_pagina': tipo,
        'presupuesto': str(args.get('presupuesto') or '').strip(),
        'preferencia_contacto': pref,
    }
    if not dry:
        set_lead_data(ctx['interaction_id'], data)
        remember_contact(ctx['tenant_id'], ctx['session_id'],
                         fact=_fact(args.get('otros_datos')), lead=data)
    faltan = [f for f in LEAD_FIELDS if not data[f]]
    return {
        'ok': True,
        'is_lead': True,
        'interview_complete': not faltan,
        'faltan': faltan,
    }


def _solicitar_llamada(ctx, args):
    return {'ok': True, 'is_lead': True, 'wants_call': True}


def _derivar_a_humano(ctx, args, dry=False):
    # Mismo camino que #stop: pausa las claves que revisa _is_contact_paused
    # (teléfono, o nombre/LID cuando la app no manda teléfono).
    if not dry:
        from .services.control import _contact_key, _display_phone, pause_for_command
        phone = ctx.get('contact_phone', '')
        name = ctx.get('contact_name', '')
        pause_for_command(
            ctx['tenant_id'], _contact_key(phone), _display_phone(phone), phone, name
        )
    return {'ok': True, 'handoff': True, 'is_lead': True}


def _consultar_info_negocio(ctx, args):
    try:
        from .models import Tenant
        info = (
            Tenant.objects.filter(slug=ctx['tenant_id'])
            .values_list('business_info', flat=True).first()
        )
    except Exception as e:
        logger.warning("No se pudo leer business_info: %s", e)
        info = ''
    if not (info or '').strip():
        return {'info': 'Sin información disponible. No inventes precios, servicios ni horarios; '
                        'ofrece derivar a una persona.'}
    return {'info': info.strip()}


def _recordar_dato(ctx, args, dry=False):
    dato = _fact(args.get('dato'))
    if not dato:
        return {'error': 'dato es requerido'}
    if not dry:
        remember_contact(ctx['tenant_id'], ctx['session_id'], fact=dato)
    return {'ok': True}


EXECUTORS = {
    'registrar_lead': _registrar_lead,
    'solicitar_llamada': _solicitar_llamada,
    'derivar_a_humano': _derivar_a_humano,
    'consultar_info_negocio': _consultar_info_negocio,
    'recordar_dato': _recordar_dato,
}


# Tipo con que cada herramienta aparece en el panel del agente (web y app). Una
# herramienta nueva solo necesita su línea aquí; los tipos válidos son ACTION_KINDS.
ACTION_KINDS = ('llamada', 'cita', 'recordatorio', 'lead', 'derivacion', 'consulta', 'memoria')
TOOL_KINDS = {
    'registrar_lead': 'lead',
    'solicitar_llamada': 'llamada',
    'derivar_a_humano': 'derivacion',
    'consultar_info_negocio': 'consulta',
    'recordar_dato': 'memoria',
}


def agent_actions(trace) -> list:
    """Acciones exitosas de la traza, listas para guardar en la interacción."""
    return [
        # arguments va como texto: sus claves las inventa el modelo y Mongo rechaza algunas ($, .)
        {'kind': TOOL_KINDS[t['name']], 'arguments': json.dumps(t['arguments'], ensure_ascii=False)}
        for t in trace or []
        if t['name'] in TOOL_KINDS and 'error' not in t['result']
    ]


# Modo prueba: no escriben Mongo ni pausan; consultar_info_negocio sí lee.
DRY_EXECUTORS = {
    **EXECUTORS,
    'registrar_lead': partial(_registrar_lead, dry=True),
    'derivar_a_humano': partial(_derivar_a_humano, dry=True),
    'recordar_dato': partial(_recordar_dato, dry=True),
}


def execute_tool(name, args, context, executors=None) -> dict:
    """Ejecuta una herramienta por nombre. Nunca lanza."""
    fn = (executors or EXECUTORS).get(name)
    if fn is None:
        return {'error': f'herramienta desconocida: {name}'}
    if not isinstance(args, dict):
        return {'error': 'argumentos inválidos'}
    try:
        return fn(context, args)
    except Exception as e:
        logger.warning("Fallo la herramienta %s: %s", name, e)
        return {'error': f'fallo al ejecutar {name}'}

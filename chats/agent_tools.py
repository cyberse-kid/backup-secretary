# chats/agent_tools.py
# Herramientas (tool calling) del agente de WhatsApp: definiciones para Groq y
# sus ejecutores. Cada ejecutor recibe (context, args) y devuelve un dict
# pequeño; nunca lanza. Los flags is_lead/wants_call/interview_complete/handoff
# que devuelven los usa groq_service para armar el resultado final.
import json
import logging
from datetime import date, datetime, timedelta
from functools import partial

from .repository import get_contact_memory, remember_contact, set_lead_data

logger = logging.getLogger(__name__)

MAX_FACT_CHARS = 160
CONTACT_PREFERENCES = ['whatsapp', 'llamada']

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
                    'interes': {
                        'type': 'string',
                        'description': 'Qué producto o servicio quiere y para qué, en una frase',
                    },
                    'nombre': {'type': 'string', 'description': 'Nombre del cliente, solo si lo dijo'},
                    'rubro': {'type': 'string', 'description': 'Negocio del cliente, solo si lo mencionó'},
                    'presupuesto': {'type': 'string', 'description': 'En CLP, solo si lo mencionó'},
                    'preferencia_contacto': {'type': 'string', 'enum': CONTACT_PREFERENCES},
                    # Aquí y no solo en recordar_dato: el modelo suele usar una herramienta por turno.
                    'otros_datos': {
                        'type': 'string',
                        'description': (
                            'Todo lo demás útil que dijo en este mensaje, en una frase: comuna, '
                            'horario en que puede, preferencias. Ej: "Es de Maipú, contesta en la tarde"'
                        ),
                    },
                    'completo': {
                        'type': 'boolean',
                        'description': 'true solo si ya tienes todos los datos que tus instrucciones piden reunir',
                    },
                },
                'required': ['interes'],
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
                'properties': {
                    'dato': {
                        'type': 'string',
                        'description': 'Una frase corta y completa, por ejemplo: "Tiene una peluquería en Maipú"',
                    },
                    'nombre': {'type': 'string', 'description': 'Nombre del cliente, apenas lo diga'},
                },
                'required': [],
            },
        },
    },
]


# Solo se ofrecen al modelo si el cliente tiene la agenda activada.
AGENDA_TOOLS = [
    {
        'type': 'function',
        'function': {
            'name': 'consultar_horas_libres',
            'description': 'Horas libres para una reunión o llamada. Con fecha, desde ese día; sin fecha, las más próximas.',
            'parameters': {
                'type': 'object',
                'properties': {'fecha': {'type': 'string', 'description': 'AAAA-MM-DD'}},
                'required': [],
            },
        },
    },
    {
        'type': 'function',
        'function': {
            'name': 'agendar_cita',
            'description': (
                'Agenda una reunión o llamada en un día y hora que el cliente ya eligió. Si ya tenía '
                'una, la cambia a la hora nueva. Si la hora está ocupada devuelve las libres.'
            ),
            'parameters': {
                'type': 'object',
                'properties': {
                    'fecha': {'type': 'string', 'description': 'AAAA-MM-DD'},
                    'dia': {
                        'type': 'string', 'description': 'Día de la semana de esa fecha',
                        'enum': ['lunes', 'martes', 'miércoles', 'jueves', 'viernes', 'sábado', 'domingo'],
                    },
                    'hora': {'type': 'string', 'description': 'HH:MM en 24 horas, por ejemplo 16:00'},
                    'tipo': {'type': 'string', 'enum': ['llamada', 'reunion']},
                    'motivo': {'type': 'string', 'description': 'De qué quiere hablar, en una frase'},
                    'nombre': {'type': 'string', 'description': 'Nombre del cliente, si lo dijo'},
                },
                'required': ['fecha', 'dia', 'hora', 'tipo'],
            },
        },
    },
    {
        'type': 'function',
        'function': {
            'name': 'cancelar_cita',
            'description': 'Anula la próxima cita de este cliente, solo si lo pide.',
            'parameters': {'type': 'object', 'properties': {}, 'required': []},
        },
    },
]


def _fact(value) -> str:
    text = ' '.join(str(value or '').split())[:MAX_FACT_CHARS]
    # El modelo a veces rellena el campo cuando no hay nada que guardar.
    return '' if text.lower().strip('.') in ('n/a', 'na', 'ninguno', 'ninguna', 'nada', '-') else text


def _name(value) -> str:
    name = _fact(value)
    return '' if name.lower() == 'cliente' else name  # el modelo rellena cuando no lo sabe


def known_name(tenant_id: str, session_id: str) -> str:
    """El nombre que el cliente dijo (el de WhatsApp puede ser un apodo); '' si no se sabe."""
    try:
        return ((get_contact_memory(tenant_id, session_id) or {}).get('lead') or {}).get('nombre', '')
    except Exception as e:
        logger.warning('No se pudo leer el nombre del contacto: %s', e)
        return ''


def _name_appointment(ctx, name):
    """Pone el nombre recién dicho en la cita que ya estaba tomada."""
    from . import agenda
    try:
        current = agenda.next_for_contact(ctx['tenant_id'], ctx['session_id'])
        if current and current.get('contact_name') != name:
            agenda.update_appointment(ctx['tenant_id'], current['_id'], {'contact_name': name})
    except Exception as e:
        logger.warning('No se pudo poner el nombre en la cita: %s', e)


def _registrar_lead(ctx, args, dry=False):
    data = {k: str(args.get(k) or '').strip()
            for k in ('interes', 'rubro', 'presupuesto', 'preferencia_contacto')}
    if not data['interes']:
        return {'error': 'interes es requerido'}
    data['preferencia_contacto'] = data['preferencia_contacto'].lower()
    if data['preferencia_contacto'] not in ('', *CONTACT_PREFERENCES):
        return {'error': 'preferencia_contacto debe ser whatsapp o llamada'}
    data['nombre'] = _name(args.get('nombre')) or known_name(ctx['tenant_id'], ctx['session_id'])
    if not dry:
        set_lead_data(ctx['interaction_id'], data)
        remember_contact(ctx['tenant_id'], ctx['session_id'],
                         fact=_fact(args.get('otros_datos')), lead=data)
        if data['nombre']:
            _name_appointment(ctx, data['nombre'])
    result = {'ok': True, 'is_lead': True, 'interview_complete': args.get('completo') is True}
    if data['preferencia_contacto'] == 'llamada':
        result.update(wants_call=True, **_cuando_llamar(ctx))
    if not data['nombre']:
        result.update(interview_complete=False, falta='El nombre del cliente. Pregúntaselo antes de despedirte.')
    return result


def _cuando_llamar(ctx) -> dict:
    """Lo que falta para concretar una llamada. Va en el resultado porque los prompts de cierre lo saltan."""
    from . import agenda
    try:
        config = agenda.get_settings(ctx['tenant_id'])
        booked = config['enabled'] and agenda.next_for_contact(ctx['tenant_id'], ctx['session_id'])
        slots = config['enabled'] and not booked and _horas_libres(ctx, datetime.now(agenda.TZ).date(), config)
    except Exception as e:  # el pedido de llamada ya vale aunque falle la agenda
        logger.warning('No se pudo leer la agenda: %s', e)
        return {}
    if booked:
        return {}
    if not config['enabled']:
        return {'instruccion': 'Si el cliente no ha dicho cuándo puede hablar, todavía no te despidas: pregúntale '
                               'qué día y hora le acomoda y guárdalo en otros_datos. No confirmes la hora: di que '
                               'el equipo la confirmará.'}
    return {'horas_libres': slots,
            'instruccion': 'La llamada aún no tiene hora. Si el cliente ya la dijo, usa agendar_cita ahora; si no, '
                           'todavía no te despidas: ofrécele dos o tres horas libres y pregúntale cuál le acomoda.'}


def _solicitar_llamada(ctx, args):
    return {'ok': True, 'is_lead': True, 'wants_call': True, **_cuando_llamar(ctx)}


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
    # El nombre va aparte: registrar_lead exige un interés y el cliente suele decir su nombre antes.
    dato, nombre = _fact(args.get('dato')), _name(args.get('nombre'))
    if not (dato or nombre):
        return {'error': 'dato o nombre es requerido'}
    if not dry:
        remember_contact(ctx['tenant_id'], ctx['session_id'], fact=dato, lead={'nombre': nombre})
        if nombre:
            _name_appointment(ctx, nombre)
    return {'ok': True}


def _horas_libres(ctx, day, config, ignore_id=''):
    from . import agenda
    today = datetime.now(agenda.TZ).date()
    if day > today + timedelta(days=agenda.MAX_DAYS_AHEAD):
        return f'solo se agenda hasta {agenda.MAX_DAYS_AHEAD} días hacia adelante'
    return (agenda.next_free_days(ctx['tenant_id'], max(day, today), config, ignore_id=ignore_id)
            or 'no quedan horas libres en esas dos semanas')


def _consultar_horas_libres(ctx, args):
    from . import agenda
    try:
        day = date.fromisoformat(args['fecha']) if args.get('fecha') else datetime.now(agenda.TZ).date()
    except (TypeError, ValueError):
        return {'error': 'fecha debe ser AAAA-MM-DD'}
    return {'horas_libres': _horas_libres(ctx, day, agenda.get_settings(ctx['tenant_id']))}


def _agendar_cita(ctx, args, dry=False):
    from . import agenda
    tipo = args.get('tipo')
    if tipo not in agenda.KINDS:
        return {'error': f'tipo debe ser uno de {list(agenda.KINDS)}'}
    try:
        local = datetime.fromisoformat(f"{args.get('fecha')}T{args.get('hora')}")
    except ValueError:
        return {'error': 'fecha debe ser AAAA-MM-DD y hora HH:MM'}
    # El modelo a veces calcula mal la fecha; el día que dijo el cliente la delata.
    real_day = agenda.WEEKDAYS[local.weekday()]
    if args.get('dia') and args['dia'] != real_day:
        return {'error': f"{local.date()} es {real_day}, no {args['dia']}: corrige la fecha"}
    tenant_id = ctx['tenant_id']
    config = agenda.get_settings(tenant_id)
    if not config['enabled']:
        return {'error': 'la agenda está desactivada'}
    local = local.replace(tzinfo=agenda.TZ)
    # Un cliente tiene una sola cita vigente: pedir otra hora la mueve. Así una llamada repetida no duplica.
    current = agenda.next_for_contact(tenant_id, ctx['session_id']) or {}
    ignore_id = current.get('_id', '')

    def busy():
        return {'error': 'esa hora no está disponible',
                'horas_libres': _horas_libres(ctx, local.date(), config, ignore_id)}

    today = datetime.now(agenda.TZ).date()
    if (local.date() > today + timedelta(days=agenda.MAX_DAYS_AHEAD)
            or local not in agenda.free_slots(tenant_id, local.date(), config, ignore_id)):
        return busy()
    said = _name(args.get('nombre'))
    name = said or known_name(tenant_id, ctx['session_id'])
    if not dry:
        reason = _fact(args.get('motivo'))
        try:
            if current:
                changes = {'starts_at': local, 'kind': tipo, **({'contact_name': name} if name else {})}
                if reason:
                    changes['reason'] = reason
                doc = agenda.update_appointment(tenant_id, ignore_id, changes)
            else:
                doc = agenda.create_appointment(
                    tenant_id, local, tipo, contact_name=name or ctx.get('contact_name', ''), contact_phone=ctx.get('contact_phone', ''),
                    reason=reason, source='agente', session_id=ctx['session_id'],
                    interaction_id=ctx.get('interaction_id', ''))
        except agenda.AgendaConflict:
            return busy()
        if said:
            remember_contact(tenant_id, ctx['session_id'], lead={'nombre': said})
        _notify_owner(doc, 'Cita cambiada' if current else 'Nueva cita', 'new_appointment')
    when = agenda.describe(local)
    return {'ok': True, 'agendada': when, 'tipo': tipo,
            'instruccion': f'En tu respuesta confirma que quedó para el {when}'
                           + ('' if name else ' y pregúntale su nombre')}


def _cancelar_cita(ctx, args, dry=False):
    from . import agenda
    current = agenda.next_for_contact(ctx['tenant_id'], ctx['session_id'])
    if not current:
        return {'error': 'este cliente no tiene citas próximas'}
    if not dry:
        agenda.update_appointment(ctx['tenant_id'], current['_id'], {'status': 'cancelada'})
        _notify_owner(current, 'Cita cancelada', 'appointment_cancelled')
    return {'ok': True, 'cancelada': agenda.describe(current['starts_at'])}


def _notify_owner(doc, title, push_type):
    """Avisa al dueño; si falla, la cita ya quedó guardada y no debe parecer un error."""
    from . import agenda
    try:
        from notifications.fcm_service import notify_tenant
        kind = 'Llamada' if doc['kind'] == 'llamada' else 'Reunión'
        who = doc.get('contact_name') or doc.get('contact_phone') or 'un cliente'
        notify_tenant(doc['tenant_id'], title, f"{kind} con {who}, {agenda.describe(doc['starts_at'])}", {
            'type': push_type, 'appointment_id': doc['_id'],
            'starts_at': agenda.serialize(doc)['starts_at'],
        })
    except Exception as e:
        logger.warning("No se pudo avisar de la cita: %s", e)


EXECUTORS = {
    'registrar_lead': _registrar_lead,
    'solicitar_llamada': _solicitar_llamada,
    'derivar_a_humano': _derivar_a_humano,
    'consultar_info_negocio': _consultar_info_negocio,
    'recordar_dato': _recordar_dato,
    'consultar_horas_libres': _consultar_horas_libres,
    'agendar_cita': _agendar_cita,
    'cancelar_cita': _cancelar_cita,
}


# Tipo con que cada herramienta aparece en el panel del agente (web y app). Una
# herramienta nueva solo necesita su línea aquí; los tipos válidos son ACTION_KINDS.
ACTION_KINDS = ('llamada', 'cita', 'recordatorio', 'lead', 'derivacion', 'consulta', 'memoria', 'cancelacion')
TOOL_KINDS = {
    'registrar_lead': 'lead',
    'solicitar_llamada': 'llamada',
    'derivar_a_humano': 'derivacion',
    'consultar_info_negocio': 'consulta',
    'recordar_dato': 'memoria',
    'consultar_horas_libres': 'consulta',
    'agendar_cita': 'cita',
    'cancelar_cita': 'cancelacion',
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
    'agendar_cita': partial(_agendar_cita, dry=True),
    'cancelar_cita': partial(_cancelar_cita, dry=True),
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

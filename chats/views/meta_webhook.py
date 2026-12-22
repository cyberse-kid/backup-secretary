import hashlib
import hmac
import json
import logging
import os
import tempfile

from django.conf import settings
from django.http import HttpResponse
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from ..audio_service import transcribe
from ..models import Tenant
from ..repository import save_webhook_event
from ..services.control import _is_contact_paused
from ..whatsapp_cloud import download_media, send_text
from .webhook import process_whatsapp_message

logger = logging.getLogger(__name__)

AUDIO_FALLBACK_TEXT = 'Disculpa, no pude escuchar bien tu audio. ¿Me lo puedes repetir o escribir?'
AUDIO_EXTENSIONS = {'audio/ogg': '.ogg', 'audio/mpeg': '.mp3', 'audio/mp4': '.m4a'}


def _transcribe_media(media_id: str) -> str:
    """Texto de un audio de WhatsApp; '' si no se pudo descargar o entender."""
    path = None
    try:
        content, mime = download_media(media_id)
        ext = AUDIO_EXTENSIONS.get(mime.split(';')[0].strip().lower(), '')
        with tempfile.NamedTemporaryFile(suffix=ext, delete=False) as tmp:
            path = tmp.name
            tmp.write(content)
        return transcribe(path)['text']
    except Exception:
        logger.exception('Meta webhook: no se pudo transcribir un audio')
        return ''
    finally:
        if path:
            os.unlink(path)


def _incoming_messages(payload):
    """Textos y audios entrantes: (wa_id, nombre, tipo, texto o media_id, wamid, phone_number_id)."""
    for entry in payload.get('entry') or []:
        for change in (entry.get('changes') or []) if isinstance(entry, dict) else []:
            value = change.get('value') if isinstance(change, dict) else None
            if not isinstance(value, dict):
                continue
            names = {
                c.get('wa_id'): (c.get('profile') or {}).get('name', '')
                for c in value.get('contacts') or [] if isinstance(c, dict)
            }
            metadata = value.get('metadata')
            phone_number_id = str((metadata or {}).get('phone_number_id') or '') if isinstance(metadata, dict) else ''
            for m in value.get('messages') or []:
                if not isinstance(m, dict) or m.get('type') not in ('text', 'audio'):
                    continue
                kind = m['type']
                wa_id = str(m.get('from') or '')
                body = str((m.get(kind) or {}).get('body' if kind == 'text' else 'id') or '')
                if wa_id and body:
                    yield wa_id, names.get(wa_id, ''), kind, body, str(m.get('id') or ''), phone_number_id


def _reply_to_incoming(payload):
    # shortcut: responde en línea (Groq + envío) antes del 200; si Meta empieza
    # a reintentar por demora, pasar esto a una cola/tarea en segundo plano.
    # Los reintentos igual se cortan por wamid en process_whatsapp_message.
    for wa_id, name, kind, body, wamid, phone_number_id in _incoming_messages(payload):
        try:
            tenant_id = settings.WHATSAPP_TENANT_ID
            tenant = (Tenant.objects.filter(whatsapp_phone_number_id=phone_number_id).first()
                      if phone_number_id else None)
            if tenant:
                if not tenant.is_active:
                    logger.info('Meta webhook: cliente inactivo, mensaje ignorado')
                    continue
                tenant_id = tenant.slug
            if kind == 'audio':
                # La pausa se revisa antes: ni transcribir ni pedir que repita en un chat pausado.
                if _is_contact_paused(tenant_id, f'+{wa_id}', name):
                    continue
                body = _transcribe_media(body)
                if not body:
                    send_text(wa_id, AUDIO_FALLBACK_TEXT, phone_number_id=phone_number_id or None)
                    continue
            result = process_whatsapp_message(tenant_id, {
                'contact_phone': f'+{wa_id}',
                'contact_name':  name,
                'message':       body,
                'message_id':    wamid,
                'message_type':  kind,
            })
            reply = result.get('reply')
            if reply:
                send_text(wa_id, reply, phone_number_id=phone_number_id or None)
        except Exception:
            logger.exception('Meta webhook: no se pudo responder un mensaje')


def _safe_eq(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode('utf-8'), b.encode('utf-8'))


def _summarize(payload) -> str:
    """Resumen sin datos personales: solo conteos y tipos de mensaje."""
    entries = payload.get('entry') if isinstance(payload, dict) else None
    entries = entries if isinstance(entries, list) else []
    messages = 0
    statuses = 0
    types = []
    for entry in entries:
        changes = entry.get('changes') if isinstance(entry, dict) else None
        for change in changes if isinstance(changes, list) else []:
            value = change.get('value') if isinstance(change, dict) else None
            if not isinstance(value, dict):
                continue
            msgs = value.get('messages')
            if isinstance(msgs, list):
                messages += len(msgs)
                types.extend(
                    str(m.get('type')) for m in msgs if isinstance(m, dict)
                )
            sts = value.get('statuses')
            if isinstance(sts, list):
                statuses += len(sts)
    obj = payload.get('object') if isinstance(payload, dict) else None
    return (
        f'object={obj} entries={len(entries)} messages={messages} '
        f'statuses={statuses} types={types}'
    )


# ── Webhook de la WhatsApp Cloud API (Meta) ─────────────────────────────────

class MetaWebhookView(APIView):
    """
    GET  /api/whatsapp/webhook/  Verificación de Meta (hub.*): devuelve el challenge.
    POST /api/whatsapp/webhook/  Eventos firmados (X-Hub-Signature-256): se
    guardan crudos en Mongo; los textos y audios entrantes se responden con Groq por la
    Cloud API. Siempre responde 200 a eventos con firma válida.
    """
    authentication_classes = []
    permission_classes = [AllowAny]

    def get(self, request):
        mode = request.query_params.get('hub.mode', '')
        token = request.query_params.get('hub.verify_token', '')
        challenge = request.query_params.get('hub.challenge', '')
        expected = settings.WHATSAPP_VERIFY_TOKEN

        if expected and mode == 'subscribe' and _safe_eq(token, expected):
            return HttpResponse(challenge, content_type='text/plain')

        logger.warning('Meta webhook: verificación rechazada')
        return HttpResponse('Forbidden', status=403, content_type='text/plain')

    def post(self, request):
        # Cuerpo crudo ANTES de tocar request.data.
        raw = request.body
        secret = settings.WHATSAPP_APP_SECRET
        signature = request.headers.get('X-Hub-Signature-256', '')

        if not secret:
            logger.warning('Meta webhook: WHATSAPP_APP_SECRET no configurado')
            return Response({'detail': 'forbidden'}, status=403)

        expected = 'sha256=' + hmac.new(
            secret.encode('utf-8'), raw, hashlib.sha256
        ).hexdigest()
        if not signature or not _safe_eq(signature, expected):
            logger.warning('Meta webhook: firma inválida')
            return Response({'detail': 'forbidden'}, status=403)

        try:
            payload = json.loads(raw.decode('utf-8'))
        except (ValueError, UnicodeDecodeError):
            return Response({'detail': 'invalid json'}, status=400)
        if not isinstance(payload, dict):
            return Response({'detail': 'invalid json'}, status=400)

        logger.info('Meta webhook: %s', _summarize(payload))

        try:
            save_webhook_event(payload)
        except Exception:
            # 200 igual: un fallo nuestro no debe provocar reintentos de Meta.
            logger.exception('Meta webhook: no se pudo guardar el evento')

        _reply_to_incoming(payload)
        return Response({'received': True}, status=200)

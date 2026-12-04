import hashlib
import hmac
import json
import logging

from django.conf import settings
from django.http import HttpResponse
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from ..repository import save_webhook_event

logger = logging.getLogger(__name__)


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
    guardan crudos en Mongo y se responde 200 rápido. No procesa mensajes.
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

        return Response({'received': True}, status=200)

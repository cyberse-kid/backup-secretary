# chats/whatsapp_cloud.py
import logging

import requests
from django.conf import settings

logger = logging.getLogger(__name__)


def download_media(media_id: str) -> tuple[bytes, str]:
    """Descarga un archivo recibido por WhatsApp: (contenido, mime_type). Lanza si falla."""
    headers = {'Authorization': f'Bearer {settings.WHATSAPP_ACCESS_TOKEN}'}
    meta = requests.get(
        f'https://graph.facebook.com/{settings.WHATSAPP_GRAPH_VERSION}/{media_id}',
        headers=headers, timeout=10,
    )
    meta.raise_for_status()
    info = meta.json()
    media = requests.get(info['url'], headers=headers, timeout=20)
    media.raise_for_status()
    return media.content, info.get('mime_type', '')


def send_text(to: str, body: str, phone_number_id: str | None = None) -> bool:
    """Envía un texto por la WhatsApp Cloud API. `to` es el wa_id del cliente."""
    # shortcut: un solo token (usuario del sistema del portafolio del admin) para todos los números; con Embedded Signup cada cliente necesitará su propio token.
    token = settings.WHATSAPP_ACCESS_TOKEN
    phone_number_id = phone_number_id or settings.WHATSAPP_PHONE_NUMBER_ID
    if not token or not phone_number_id:
        logger.warning('WhatsApp Cloud: faltan WHATSAPP_ACCESS_TOKEN o WHATSAPP_PHONE_NUMBER_ID')
        return False

    url = (
        f'https://graph.facebook.com/{settings.WHATSAPP_GRAPH_VERSION}/'
        f'{phone_number_id}/messages'
    )
    try:
        r = requests.post(
            url,
            headers={'Authorization': f'Bearer {token}'},
            json={
                'messaging_product': 'whatsapp',
                'to': to,
                'type': 'text',
                'text': {'body': body},
            },
            timeout=10,
        )
    except requests.RequestException:
        logger.exception('WhatsApp Cloud: error de red al enviar')
        return False
    if r.status_code >= 400:
        # El cuerpo de error de Meta no trae el token; sirve para diagnosticar.
        logger.error('WhatsApp Cloud: envío rechazado %s %s', r.status_code, r.text[:500])
        return False
    return True

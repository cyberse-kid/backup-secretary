# notifications/fcm_service.py
import logging
import os
import firebase_admin
from firebase_admin import credentials, messaging
from django.conf import settings

logger = logging.getLogger(__name__)

_firebase_ready = False

def _init_firebase():
    global _firebase_ready
    if _firebase_ready or firebase_admin._apps:
        return True
    
    path = settings.FIREBASE_CREDENTIALS_PATH
    if not os.path.exists(path):
        logger.warning(f"Firebase no configurado: {path} no existe. Las notificaciones están desactivadas.")
        return False
    
    cred = credentials.Certificate(path)
    firebase_admin.initialize_app(cred)
    _firebase_ready = True
    return True


def send_push(device_token: str, title: str, body: str, data: dict = None) -> str:
    if not _init_firebase():
        logger.warning("Firebase no disponible, notificación omitida.")
        return None

    message = messaging.Message(
        notification=messaging.Notification(title=title, body=body),
        data={str(k): str(v) for k, v in (data or {}).items()},
        android=messaging.AndroidConfig(
            priority='high',
            notification=messaging.AndroidNotification(sound='default'),
        ),
        token=device_token,
    )
    try:
        response = messaging.send(message)
        logger.info(f"FCM enviado: {response}")
        return response
    except messaging.FirebaseError as e:
        logger.error(f"FCM error: {e}")
        raise


def notify_tenant(tenant_id: str, title: str, body: str, data: dict) -> int:
    """Notifica a todos los dispositivos del cliente. Devuelve a cuántos llegó."""
    if not _init_firebase():
        return 0

    from chats.models import DeviceToken
    tokens = (
        DeviceToken.objects
        .filter(vendedor__tenant__slug=tenant_id, is_active=True)
        .values_list('token', flat=True)
    )

    sent = 0
    for token in tokens:
        try:
            send_push(device_token=token, title=title, body=body,
                      data={'tenant_id': tenant_id, **data})
            sent += 1
        except messaging.UnregisteredError:  # app desinstalada o token reemplazado
            DeviceToken.objects.filter(token=token).update(is_active=False)
        except Exception as e:
            logger.warning(f"Fallo token {token[:12]}...: {e}")
    return sent


def notify_new_lead(tenant_id: str, interaction_id: str, sender_name: str, message: str,
                    title: str = "Nuevo lead capturado", push_type: str = 'new_lead'):
    notify_tenant(tenant_id, title, f"{sender_name or 'Cliente'}: {message[:80]}",
                  {'interaction_id': interaction_id, 'type': push_type})

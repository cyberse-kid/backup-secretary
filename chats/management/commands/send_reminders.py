import logging
import os
import time

import requests
from django.core.management.base import BaseCommand
from django.db import close_old_connections

from chats.agenda import send_due_reminders

logger = logging.getLogger(__name__)

KEEP_AWAKE_MINUTES = 5


def keep_awake():
    """
    Visita la propia app por su dirección pública: el plan gratis de Azure la duerme a los ~20 min
    sin visitas, y con ella este proceso. WEBSITE_HOSTNAME solo existe en Azure.
    """
    host = os.environ.get('WEBSITE_HOSTNAME')
    if not host:
        return
    try:
        requests.get(f'https://{host}/api/health/', timeout=30)
    except requests.RequestException as e:
        logger.warning('No se pudo hacer el ping propio: %s', e)


class Command(BaseCommand):
    help = 'Envía los recordatorios de citas que ya tocan. Con --loop revisa cada minuto (startup.sh).'

    def add_arguments(self, parser):
        parser.add_argument('--loop', action='store_true')

    def handle(self, *args, loop=False, **kwargs):
        minute = 0
        while True:
            try:
                close_old_connections()
                send_due_reminders()
            except Exception:
                if not loop:
                    raise
                logger.exception('Recordatorios: falló la revisión, se reintenta en un minuto')
            if not loop:
                return
            minute += 1
            if minute % KEEP_AWAKE_MINUTES == 0:
                keep_awake()
            time.sleep(60)

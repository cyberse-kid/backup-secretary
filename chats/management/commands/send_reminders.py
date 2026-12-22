import logging
import time

from django.core.management.base import BaseCommand
from django.db import close_old_connections

from chats.agenda import send_due_reminders

logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = 'Envía los recordatorios de citas que ya tocan. Con --loop revisa cada minuto (startup.sh).'

    def add_arguments(self, parser):
        parser.add_argument('--loop', action='store_true')

    def handle(self, *args, loop=False, **kwargs):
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
            time.sleep(60)

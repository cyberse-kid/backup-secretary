# chats/management/__init__.py  (archivo vacío)
# chats/management/commands/__init__.py  (archivo vacío)

# chats/management/commands/create_indexes.py
from django.core.management.base import BaseCommand
from pymongo import ASCENDING, DESCENDING
from core.mongo import col


class Command(BaseCommand):
    help = 'Crea índices en la colección chat_interactions de MongoDB'

    def handle(self, *args, **kwargs):
        c = col('chat_interactions')

        c.create_index([('tenant_id', ASCENDING), ('created_at', DESCENDING)],
                       name='tenant_date')
        c.create_index([('tenant_id', ASCENDING), ('is_lead', ASCENDING)],
                       name='tenant_leads')
        c.create_index([('session_id', ASCENDING)],
                       name='session')
        c.create_index([('tenant_id', ASCENDING), ('updated_at', DESCENDING)],
                       name='tenant_updated')
        c.create_index([('tenant_id', ASCENDING), ('message_id', ASCENDING)],
                       name='tenant_message_id', sparse=True)

        # Contactos con el bot pausado (el negocio responde manualmente)
        p = col('chat_pauses')
        p.create_index([('tenant_id', ASCENDING), ('phone', ASCENDING)],
                       name='tenant_phone', unique=True)

        self.stdout.write(self.style.SUCCESS('Índices creados correctamente'))
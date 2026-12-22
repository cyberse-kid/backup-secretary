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

        # Respuestas enviadas (incluidos comandos) para detectar su eco.
        # El TTL las borra solas: solo interesan durante la ventana anti-eco.
        e = col('bot_outgoing_echoes')
        e.create_index([('created_at', ASCENDING)],
                       name='echo_ttl', expireAfterSeconds=3600)

        # Citas: el índice único impide dos vigentes a la misma hora aunque lleguen a la vez.
        a = col('appointments')
        a.create_index([('tenant_id', ASCENDING), ('starts_at', ASCENDING)],
                       name='tenant_slot', unique=True,
                       partialFilterExpression={'status': 'agendada'})
        a.create_index([('tenant_id', ASCENDING), ('starts_at', ASCENDING), ('status', ASCENDING)],
                       name='tenant_calendar')
        a.create_index([('status', ASCENDING), ('remind_at', ASCENDING)],
                       name='due_reminders')

        # Eventos crudos del webhook de Meta: se conservan 30 días.
        w = col('webhook_events')
        w.create_index([('received_at', ASCENDING)],
                       name='webhook_events_ttl',
                       expireAfterSeconds=30 * 24 * 3600)

        self.stdout.write(self.style.SUCCESS('Índices creados correctamente'))
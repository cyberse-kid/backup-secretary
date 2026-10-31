from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase

from chats import groq_service
from chats.repository import create_interaction, update_bot_response


class GroqMessageBuilderTests(SimpleTestCase):
    def test_build_messages_skips_current_pending_message(self):
        history = [
            {
                'text_content': 'Hola, quiero una página web',
                'bot_response': 'Claro, ¿para qué tipo de negocio?',
            },
            {
                'text_content': 'Es para una barbería',
                'bot_response': '',
            },
        ]

        with patch('chats.groq_service.get_session_history', return_value=history):
            messages = groq_service._build_messages('tenant_521234567890', 'Es para una barbería')

        user_messages = [message['content'] for message in messages if message['role'] == 'user']
        self.assertEqual(user_messages, ['Hola, quiero una página web', 'Es para una barbería'])

    def test_build_messages_keeps_repeated_message_when_previous_turn_has_response(self):
        history = [
            {
                'text_content': 'Necesito precio',
                'bot_response': 'Depende del alcance. ¿Qué tipo de página necesita?',
            },
        ]

        with patch('chats.groq_service.get_session_history', return_value=history):
            messages = groq_service._build_messages('tenant_521234567890', 'Necesito precio')

        user_messages = [message['content'] for message in messages if message['role'] == 'user']
        self.assertEqual(user_messages, ['Necesito precio', 'Necesito precio'])


class InteractionRepositoryTests(SimpleTestCase):
    def test_create_interaction_persists_audio_payload(self):
        inserted_docs = []
        collection = SimpleNamespace(insert_one=lambda doc: inserted_docs.append(doc))
        audio = {
            'original_filename': 'nota.ogg',
            'format': 'ogg',
            'transcription': 'Quiero una tienda online',
            'transcription_confidence': 0.91,
        }

        with patch('chats.repository.col', return_value=collection):
            interaction_id = create_interaction({
                'tenant_id': 'acme',
                'session_id': 'acme_521234567890',
                'message_type': 'audio',
                'platform': 'whatsapp',
                'sender_phone': '521234567890',
                'text_content': 'Quiero una tienda online',
                'audio': audio,
            })

        self.assertEqual(inserted_docs[0]['_id'], interaction_id)
        self.assertEqual(inserted_docs[0]['audio'], audio)
        self.assertFalse(inserted_docs[0]['wants_call'])
        self.assertFalse(inserted_docs[0]['interview_complete'])

    def test_update_bot_response_persists_sales_flags(self):
        updates = []
        collection = SimpleNamespace(update_one=lambda query, update: updates.append((query, update)))

        with patch('chats.repository.col', return_value=collection):
            update_bot_response(
                'interaction-1',
                '¡Perfecto! Ya tengo todo lo que necesito.',
                is_lead=True,
                wants_call=True,
                interview_complete=True,
            )

        query, update = updates[0]
        self.assertEqual(query, {'_id': 'interaction-1'})
        self.assertEqual(update['$set']['status'], 'lead_captured')
        self.assertTrue(update['$set']['is_lead'])
        self.assertTrue(update['$set']['wants_call'])
        self.assertTrue(update['$set']['interview_complete'])

from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase
from rest_framework.test import APIRequestFactory, force_authenticate

from chats import groq_service, views
from chats.services import control as control_service
from chats.views import contacts as contacts_view
from chats.views import webhook as webhook_view
from chats.repository import (
    create_interaction,
    is_recent_outgoing,
    is_contact_paused,
    list_tenant_contacts,
    pause_contact,
    remember_outgoing,
    resume_contact,
    update_bot_response,
)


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


class ContactPauseKeyTests(SimpleTestCase):
    """La app puede mandar el nombre en contact_phone; la pausa debe seguir."""

    def test_contact_key_normalizes_phone(self):
        self.assertEqual(views._contact_key('+56 9 8400 8465'), '984008465')

    def test_contact_key_falls_back_to_name(self):
        self.assertEqual(views._contact_key('Yo 🤫'), 'yo 🤫')

    def test_pause_from_chat_pauses_received_name(self):
        paused = []
        with patch.object(
            control_service, 'pause_contact',
            side_effect=lambda tenant, phone, display, **kwargs: paused.append(phone),
        ):
            views._pause_current_contact(
                'default', 'Yo 🤫', 'Yo 🤫', '984008465'
            )

        self.assertEqual(paused, ['yo 🤫'])

    def test_pause_from_lid_links_it_to_the_typed_phone(self):
        calls = []
        with patch.object(
            control_service, 'pause_contact',
            side_effect=lambda *args, **kwargs: calls.append((args, kwargs)),
        ):
            views._pause_current_contact(
                'default', '159132850077835', 'Yo 🤫',
                '984008465', '+56984008465',
            )

        phone = calls[0][0][1]
        self.assertEqual(phone, '159132850077835')
        self.assertEqual(calls[0][1]['linked_phone'], '984008465')

    def test_pause_also_pauses_current_chat_with_real_phone(self):
        paused = []
        with patch.object(
            control_service, 'pause_contact',
            side_effect=lambda tenant, phone, display, **kwargs: paused.append(phone),
        ):
            views._pause_current_contact(
                'default', '+56911111111', 'Ana', '984008465'
            )

        self.assertEqual(paused, ['911111111'])

    def test_is_contact_paused_checks_name_keys(self):
        with patch.object(
            control_service, 'is_contact_paused',
            side_effect=lambda tenant, key: key == 'yo 🤫',
        ):
            self.assertTrue(
                views._is_contact_paused('default', 'Yo 🤫', 'Yo 🤫')
            )

    def test_is_contact_paused_checks_real_phone(self):
        with patch.object(
            control_service, 'is_contact_paused',
            side_effect=lambda tenant, key: key == '984008465',
        ):
            self.assertTrue(
                views._is_contact_paused('default', '+56984008465', 'Nicolás')
            )


class WhatsAppControlCommandTests(SimpleTestCase):
    """Flujo real del webhook cuando la app manda el nombre en contact_phone."""

    def _post(self, message, contact_phone='Yo 🤫'):
        factory = APIRequestFactory()
        request = factory.post(
            '/api/whatsapp/message/',
            {
                'contact_phone': contact_phone,
                'contact_name':  'Yo 🤫',
                'message':       message,
            },
            format='json',
        )
        force_authenticate(
            request,
            user=SimpleNamespace(is_authenticated=True),
            token=SimpleNamespace(payload={'tenant_id': 'default'}),
        )
        return views.WhatsAppMessageView.as_view()(request)

    def test_stop_pauses_number_and_current_chat(self):
        paused = []
        with patch.object(
            control_service, 'pause_contact',
            side_effect=lambda tenant, phone, display, **kwargs: paused.append(phone),
        ), patch.object(control_service, '_control_password', return_value='Test1234'), \
                patch.object(control_service, 'remember_outgoing'):
            response = self._post('#stop +56984008465 Test1234')

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.data['paused'])
        self.assertIn('984008465', paused)
        self.assertIn('yo 🤫', paused)

    def test_stop_from_lid_chat_pauses_the_lid(self):
        calls = []
        with patch.object(
            control_service, 'pause_contact',
            side_effect=lambda *args, **kwargs: calls.append((args, kwargs)),
        ), patch.object(control_service, '_control_password', return_value='Test1234'), \
                patch.object(control_service, 'remember_outgoing'):
            response = self._post(
                '#stop +56984008465 Test1234',
                contact_phone='159132850077835',
            )

        self.assertEqual(response.status_code, 200)
        by_phone = {args[1]: kwargs for args, kwargs in calls}
        self.assertIn('984008465', by_phone)
        self.assertIn('159132850077835', by_phone)
        self.assertEqual(
            by_phone['159132850077835']['linked_phone'], '984008465'
        )

    def test_paused_chat_does_not_call_groq(self):
        with patch.object(control_service, 'is_contact_paused', return_value=True), \
                patch.object(webhook_view, 'get_response') as get_response:
            response = self._post('Aún así respondes')

        get_response.assert_not_called()
        self.assertEqual(response.data['reply'], '')
        self.assertTrue(response.data['paused'])

    def test_echo_of_command_reply_is_ignored(self):
        with patch.object(control_service, 'is_contact_paused', return_value=False), \
                patch.object(webhook_view, 'is_recent_outgoing', return_value=True), \
                patch.object(webhook_view, 'get_response') as get_response:
            response = self._post('Listo, pausé el bot para +56984008465.')

        get_response.assert_not_called()
        self.assertTrue(response.data['ignored'])
        self.assertEqual(response.data['reason'], 'own_message')


class PauseRepositoryTests(SimpleTestCase):
    def test_timed_pause_expires_and_fixed_pause_clears_expiry(self):
        saved, queries = [], []
        collection = SimpleNamespace(
            update_one=lambda q, u, upsert: saved.append(u['$set']) or SimpleNamespace(upserted_id=1),
            find_one=lambda q: queries.append(q),
        )
        with patch('chats.repository.col', return_value=collection):
            pause_contact('default', '984008465', minutes=60)
            pause_contact('default', '984008465')
            is_contact_paused('default', '984008465')

        self.assertEqual((saved[0]['paused_until'] - saved[0]['paused_at']).seconds // 60, 60)
        self.assertIsNone(saved[1]['paused_until'])
        self.assertEqual(queries[0]['phone'], '984008465')
        self.assertEqual(queries[0]['$or'][0], {'paused_until': None})
        self.assertIn('$gt', queries[0]['$or'][1]['paused_until'])

    def test_resume_contact_also_removes_linked_lid(self):
        queries = []

        def delete_many(query):
            queries.append(query)
            return SimpleNamespace(deleted_count=1)

        collection = SimpleNamespace(delete_many=delete_many)
        with patch('chats.repository.col', return_value=collection):
            result = resume_contact('default', '984008465')

        self.assertTrue(result)
        self.assertEqual(queries[0]['$or'], [
            {'phone': '984008465'},
            {'linked_phone': '984008465'},
        ])


class OutgoingEchoRepositoryTests(SimpleTestCase):
    def test_remembered_reply_is_recognized_as_echo(self):
        docs = {}

        class FakeCollection:
            def update_one(self, query, update, upsert=False):
                docs[query['_id']] = dict(update['$set'])

            def find_one(self, query):
                doc = docs.get(query['_id'])
                if doc is None:
                    return None
                return doc if doc['created_at'] >= query['created_at']['$gte'] else None

        with patch('chats.repository.col', return_value=FakeCollection()):
            remember_outgoing('default', 'default_Yo 🤫', 'Listo, pausé el bot')

            self.assertTrue(is_recent_outgoing(
                'default', '  Listo,   pausé el bot ', 180
            ))
            self.assertFalse(is_recent_outgoing(
                'otro-tenant', 'Listo, pausé el bot', 180
            ))
            self.assertFalse(is_recent_outgoing(
                'default', 'Aún así respondes', 180
            ))


class TenantContactsRepositoryTests(SimpleTestCase):
    def test_contacts_list_marks_paused_contacts(self):
        aggregated = [{
            '_id': 'default_+56984008465',
            'sender_phone': '+56984008465',
            'sender_name': 'Nicolás',
            'last_message': 'hola',
            'is_lead': True,
            'message_count': 3,
            'last_activity': 'never-formatted-here',
        }]
        collection = SimpleNamespace(
            aggregate=lambda pipeline, allowDiskUse=False: iter(aggregated)
        )
        with patch('chats.repository.col', return_value=collection), \
                patch(
                    'chats.repository.list_paused_contacts',
                    return_value=[{
                        'phone': '159132850077835',
                        'linked_phone': '984008465',
                    }],
                ):
            contacts = list_tenant_contacts('default')

        self.assertEqual(contacts[0]['session_id'], 'default_+56984008465')
        self.assertTrue(contacts[0]['paused'])
        self.assertEqual(contacts[0]['message_count'], 3)
        self.assertTrue(contacts[0]['is_lead'])

    def test_fixed_pause_wins_over_timed_pause(self):
        doc = {'_id': 'default_+56984008465', 'sender_phone': '+56984008465'}
        fixed = {'phone': '984008465', 'paused_until': None}
        timed = {'phone': '1@lid', 'linked_phone': '984008465', 'paused_until': 'luego'}
        collection = SimpleNamespace(aggregate=lambda *a, **k: iter([dict(doc)]))
        for pauses, expected in (([fixed, timed], None), ([timed, fixed], None), ([timed], 'luego')):
            with patch('chats.repository.col', return_value=collection), \
                    patch('chats.repository.list_paused_contacts', return_value=pauses):
                contact = list_tenant_contacts('default')[0]
            self.assertTrue(contact['paused'])
            self.assertEqual(contact['paused_until'], expected)

    def test_contacts_list_marks_active_contacts(self):
        aggregated = [{
            '_id': 'default_+56911111111',
            'sender_phone': '+56911111111',
            'sender_name': 'Ana',
            'last_message': 'hola',
            'is_lead': False,
            'message_count': 1,
            'last_activity': None,
        }]
        collection = SimpleNamespace(
            aggregate=lambda pipeline, allowDiskUse=False: iter(aggregated)
        )
        with patch('chats.repository.col', return_value=collection), \
                patch(
                    'chats.repository.list_paused_contacts',
                    return_value=[],
                ):
            contacts = list_tenant_contacts('default')

        self.assertFalse(contacts[0]['paused'])


class ContactApiTests(SimpleTestCase):
    """Endpoints REST de contactos usados por la app Android."""

    def _request(self, factory_method, path, payload):
        factory = APIRequestFactory()
        if factory_method == 'get':
            request = factory.get(path)
        else:
            request = factory.post(path, payload, format='json')
        force_authenticate(
            request,
            user=SimpleNamespace(is_authenticated=True),
            token=SimpleNamespace(payload={'tenant_id': 'default'}),
        )
        return request

    def test_contact_list_serializes_last_activity(self):
        response_data = [{
            'session_id': 'default_+56984008465',
            'sender_phone': '+56984008465',
            'sender_name': 'Nicolás',
            'last_activity': SimpleNamespace(isoformat=lambda: '2026-11-06T14:00:00+00:00'),
        }]
        with patch.object(
            contacts_view, 'list_tenant_contacts', return_value=response_data
        ):
            request = self._request('get', '/api/contacts/', {})
            response = views.ContactListView.as_view()(request)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.data['results'][0]['last_activity'],
            '2026-11-06T14:00:00+00:00',
        )

    def test_pause_endpoint_pauses_contact_keys(self):
        paused = []
        payload = {
            'contact_phone': '+56984008465',
            'contact_name': 'Nicolás',
        }
        with patch.object(
            contacts_view,
            'pause_contact',
            side_effect=lambda tenant, phone, display, **kwargs: paused.append(phone),
        ):
            request = self._request('post', '/api/contacts/pause/', payload)
            response = views.ContactPauseView.as_view()(request)

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.data['paused'])
        self.assertEqual(paused, ['984008465'])

    def test_pause_endpoint_pauses_chats_identified_by_name(self):
        paused = []
        payload = {
            'contact_phone': 'Yo 🤫',
            'contact_name': 'Yo 🤫',
        }
        with patch.object(
            contacts_view,
            'pause_contact',
            side_effect=lambda tenant, phone, display, **kwargs: paused.append(phone),
        ):
            request = self._request('post', '/api/contacts/pause/', payload)
            response = views.ContactPauseView.as_view()(request)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(paused, ['yo 🤫'])

    def test_pause_endpoint_validates_minutes(self):
        for minutes, status in ((60, 200), (0, 400), (1441, 400), ('60', 400), (True, 400)):
            with patch.object(contacts_view, 'pause_contact') as pause:
                request = self._request('post', '/api/contacts/pause/', {
                    'contact_phone': '+56984008465', 'minutes': minutes})
                response = views.ContactPauseView.as_view()(request)
            self.assertEqual(response.status_code, status, minutes)
            self.assertEqual(pause.called, status == 200)

    def test_messages_and_reset_are_scoped_to_the_tenant(self):
        queries = []

        class Cursor(list):
            def sort(self, *a): return self
            def limit(self, n): return self

        when = SimpleNamespace(isoformat=lambda: '2026-11-06T14:00:00')
        collection = SimpleNamespace(
            find=lambda q, fields: queries.append(q) or Cursor([
                {'_id': 'b', 'created_at': when}, {'_id': 'a', 'created_at': when}]),
            update_many=lambda q, u: queries.append(q) or SimpleNamespace(matched_count=0),
            delete_one=lambda q: None,  # ficha del contacto
        )
        with patch('chats.repository.col', return_value=collection):
            messages = views.ContactMessagesView.as_view()(
                self._request('get', '/api/contacts/messages/?session_id=otro_1', {}))
            reset = views.ContactResetView.as_view()(
                self._request('post', '/api/contacts/reset/', {'session_id': 'otro_1'}))

        self.assertEqual([m['_id'] for m in messages.data['results']], ['a', 'b'])
        self.assertEqual(reset.status_code, 404)
        self.assertEqual(queries, [{'tenant_id': 'default', 'session_id': 'otro_1'}] * 2)

    def test_pause_endpoint_requires_a_reference(self):
        with patch.object(contacts_view, 'pause_contact') as pause_contact:
            request = self._request('post', '/api/contacts/pause/', {})
            response = views.ContactPauseView.as_view()(request)

        self.assertEqual(response.status_code, 400)
        pause_contact.assert_not_called()

    def test_resume_endpoint_resumes_contact_keys(self):
        resumed = []
        payload = {
            'contact_phone': '+56984008465',
            'contact_name': 'Nicolás',
        }
        with patch.object(
            contacts_view,
            'resume_contact',
            side_effect=lambda tenant, phone: resumed.append(phone),
        ):
            request = self._request('post', '/api/contacts/resume/', payload)
            response = views.ContactResumeView.as_view()(request)

        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.data['paused'])
        self.assertEqual(resumed, ['984008465'])

    def test_resume_endpoint_requires_a_reference(self):
        with patch.object(contacts_view, 'resume_contact') as resume_contact:
            request = self._request('post', '/api/contacts/resume/', {})
            response = views.ContactResumeView.as_view()(request)

        self.assertEqual(response.status_code, 400)
        resume_contact.assert_not_called()

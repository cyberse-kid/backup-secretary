import hashlib
import hmac
import json
import os
import tempfile
from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase, override_settings

URL = '/api/whatsapp/webhook/'
SECRET = 'app-secret'
TOKEN = 'verify-me'
SAVE = 'chats.views.meta_webhook.save_webhook_event'


def _sign(body: bytes, secret: str = SECRET) -> str:
    return 'sha256=' + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


@override_settings(WHATSAPP_VERIFY_TOKEN=TOKEN)
class MetaWebhookVerifyTests(SimpleTestCase):
    def _get(self, **params):
        return self.client.get(URL, params)

    def test_challenge_en_texto_plano(self):
        r = self._get(**{'hub.mode': 'subscribe', 'hub.verify_token': TOKEN,
                         'hub.challenge': '123'})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.content, b'123')
        self.assertTrue(r['Content-Type'].startswith('text/plain'))

    def test_token_incorrecto(self):
        r = self._get(**{'hub.mode': 'subscribe', 'hub.verify_token': 'x',
                         'hub.challenge': '123'})
        self.assertEqual(r.status_code, 403)

    def test_modo_distinto(self):
        r = self._get(**{'hub.mode': 'unsubscribe', 'hub.verify_token': TOKEN,
                         'hub.challenge': '123'})
        self.assertEqual(r.status_code, 403)

    @override_settings(WHATSAPP_VERIFY_TOKEN='')
    def test_setting_vacio_rechaza(self):
        r = self._get(**{'hub.mode': 'subscribe', 'hub.verify_token': '',
                         'hub.challenge': '123'})
        self.assertEqual(r.status_code, 403)

    def test_no_exige_jwt(self):
        r = self._get(**{'hub.mode': 'subscribe', 'hub.verify_token': TOKEN,
                         'hub.challenge': '1'})
        self.assertNotIn(r.status_code, (401, 403))


@override_settings(WHATSAPP_APP_SECRET=SECRET)
class MetaWebhookEventTests(SimpleTestCase):
    payload = {
        'object': 'whatsapp_business_account',
        'entry': [{'changes': [{'value': {
            'messages': [{'type': 'text', 'text': {'body': 'secreto'}}],
            'statuses': [],
        }}]}],
    }

    def _post(self, body=None, signature=None, sign=True):
        body = json.dumps(self.payload).encode() if body is None else body
        headers = {}
        if signature is not None:
            headers['HTTP_X_HUB_SIGNATURE_256'] = signature
        elif sign:
            headers['HTTP_X_HUB_SIGNATURE_256'] = _sign(body)
        return self.client.post(URL, data=body, content_type='application/json',
                                **headers)

    @patch(SAVE)
    def test_firma_valida(self, save):
        r = self._post()
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json(), {'received': True})
        save.assert_called_once_with(self.payload)

    @patch(SAVE)
    def test_firma_invalida(self, save):
        r = self._post(signature='sha256=' + '0' * 64)
        self.assertEqual(r.status_code, 403)
        save.assert_not_called()

    @patch(SAVE)
    def test_firma_ausente(self, save):
        r = self._post(sign=False)
        self.assertEqual(r.status_code, 403)
        save.assert_not_called()

    @override_settings(WHATSAPP_APP_SECRET='')
    @patch(SAVE)
    def test_secret_vacio(self, save):
        body = json.dumps(self.payload).encode()
        r = self._post(body=body, signature=_sign(body, ''))
        self.assertEqual(r.status_code, 403)
        save.assert_not_called()

    @patch(SAVE)
    def test_json_invalido(self, save):
        r = self._post(body=b'no es json')
        self.assertEqual(r.status_code, 400)
        save.assert_not_called()

    @patch(SAVE, side_effect=RuntimeError('mongo caido'))
    def test_fallo_al_guardar_responde_200(self, save):
        with self.assertLogs('chats.views.meta_webhook', level='ERROR'):
            r = self._post()
        self.assertEqual(r.status_code, 200)

    @patch(SAVE)
    def test_no_exige_jwt(self, save):
        r = self._post()
        self.assertNotEqual(r.status_code, 401)


PROCESS = 'chats.views.meta_webhook.process_whatsapp_message'
SEND = 'chats.views.meta_webhook.send_text'


@override_settings(WHATSAPP_APP_SECRET=SECRET, WHATSAPP_TENANT_ID='t1')
class MetaWebhookReplyTests(SimpleTestCase):
    def _post(self, value):
        payload = {'object': 'whatsapp_business_account',
                   'entry': [{'changes': [{'value': value}]}]}
        body = json.dumps(payload).encode()
        return self.client.post(URL, data=body, content_type='application/json',
                                HTTP_X_HUB_SIGNATURE_256=_sign(body))

    text_value = {
        'contacts': [{'wa_id': '56911111111', 'profile': {'name': 'Ana'}}],
        'messages': [{'from': '56911111111', 'id': 'wamid.1', 'type': 'text',
                      'text': {'body': 'Hola'}}],
    }

    @patch(SAVE)
    @patch(SEND)
    @patch(PROCESS, return_value={'reply': '¡Hola Ana!'})
    def test_texto_se_procesa_y_responde(self, process, send, save):
        r = self._post(self.text_value)
        self.assertEqual(r.status_code, 200)
        process.assert_called_once_with('t1', {
            'contact_phone': '+56911111111', 'contact_name': 'Ana',
            'message': 'Hola', 'message_id': 'wamid.1', 'message_type': 'text',
        })
        send.assert_called_once_with('56911111111', '¡Hola Ana!', phone_number_id=None)

    def _con_numero(self, tenant):
        value = {**self.text_value, 'metadata': {'phone_number_id': '999'}}
        with patch('chats.views.meta_webhook.Tenant') as T:
            T.objects.filter.return_value.first.return_value = tenant
            self._post(value)

    @patch(SAVE)
    @patch(SEND)
    @patch(PROCESS, return_value={'reply': 'ok'})
    def test_numero_con_tenant_activo(self, process, send, save):
        self._con_numero(SimpleNamespace(slug='acme', is_active=True))
        self.assertEqual(process.call_args.args[0], 'acme')
        send.assert_called_once_with('56911111111', 'ok', phone_number_id='999')

    @patch(SAVE)
    @patch(SEND)
    @patch(PROCESS, return_value={'reply': 'ok'})
    def test_numero_sin_tenant_usa_default(self, process, send, save):
        self._con_numero(None)
        self.assertEqual(process.call_args.args[0], 't1')
        send.assert_called_once_with('56911111111', 'ok', phone_number_id='999')

    @patch(SAVE)
    @patch(SEND)
    @patch(PROCESS)
    def test_numero_con_tenant_inactivo_ignora(self, process, send, save):
        self._con_numero(SimpleNamespace(slug='acme', is_active=False))
        process.assert_not_called()
        send.assert_not_called()

    @patch(SAVE)
    @patch(SEND)
    @patch(PROCESS, return_value={'reply': '', 'ignored': True})
    def test_reply_vacio_no_envia(self, process, send, save):
        self._post(self.text_value)
        send.assert_not_called()

    @patch(SAVE)
    @patch(SEND)
    @patch(PROCESS)
    def test_status_y_no_texto_se_ignoran(self, process, send, save):
        self._post({'statuses': [{'id': 'wamid.1', 'status': 'read'}],
                    'messages': [{'from': '569', 'type': 'image', 'image': {}}]})
        process.assert_not_called()
        send.assert_not_called()

    @patch(SAVE)
    @patch(SEND)
    @patch(PROCESS, side_effect=RuntimeError('groq caido'))
    def test_error_al_procesar_responde_200(self, process, send, save):
        with self.assertLogs('chats.views.meta_webhook', level='ERROR'):
            r = self._post(self.text_value)
        self.assertEqual(r.status_code, 200)
        send.assert_not_called()


VIEW = 'chats.views.meta_webhook.'


@override_settings(WHATSAPP_APP_SECRET=SECRET, WHATSAPP_TENANT_ID='t1')
@patch(SAVE)
@patch(SEND)
@patch(PROCESS, return_value={'reply': 'ok'})
class MetaWebhookAudioTests(SimpleTestCase):
    def _audio(self, paused=False, mime='audio/ogg; codecs=opus', **transcribe):
        body = json.dumps({'entry': [{'changes': [{'value': {
            'messages': [{'from': '569', 'id': 'wamid.2', 'type': 'audio',
                          'audio': {'id': 'media1'}}]}}]}]}).encode()
        with patch(VIEW + '_is_contact_paused', return_value=paused), \
                patch(VIEW + 'download_media', return_value=(b'x', mime)) as download, \
                patch(VIEW + 'transcribe', **transcribe) as tr:
            r = self.client.post(URL, data=body, content_type='application/json',
                                 HTTP_X_HUB_SIGNATURE_256=_sign(body))
        self.assertEqual(r.status_code, 200)
        return download, tr

    def test_audio_se_transcribe_y_responde(self, process, send, save):
        download, tr = self._audio(return_value={'text': 'quiero un bot'})
        download.assert_called_once_with('media1')
        path = tr.call_args.args[0]
        self.assertTrue(path.endswith('.ogg'))
        self.assertFalse(os.path.exists(path))  # no queda el audio en disco
        data = process.call_args.args[1]
        self.assertEqual((data['message'], data['message_type']), ('quiero un bot', 'audio'))
        send.assert_called_once_with('569', 'ok', phone_number_id=None)

    def test_audio_que_no_se_entiende_pide_repetir(self, process, send, save):
        from chats.views.meta_webhook import AUDIO_FALLBACK_TEXT
        self._audio(return_value={'text': ''})
        with self.assertLogs('chats.views.meta_webhook', level='ERROR'):
            self._audio(side_effect=ValueError('formato'), mime='audio/amr')
        process.assert_not_called()
        self.assertEqual([c.args[1] for c in send.call_args_list], [AUDIO_FALLBACK_TEXT] * 2)

    def test_audio_en_chat_pausado_se_ignora(self, process, send, save):
        download, _ = self._audio(paused=True)
        for mock in (download, process, send):
            mock.assert_not_called()


class TranscribeFallbackTests(SimpleTestCase):
    def test_pasa_al_segundo_modelo(self):
        from chats import audio_service
        with tempfile.TemporaryDirectory() as d, \
                patch.object(audio_service, '_get_groq_client') as get_client:
            path = os.path.join(d, 'a.ogg')
            open(path, 'wb').close()
            create = get_client.return_value.audio.transcriptions.create
            create.side_effect = [RuntimeError('429'), SimpleNamespace(text=' hola ')]
            self.assertEqual(audio_service.transcribe(path)['text'], 'hola')
        self.assertEqual([c.kwargs['model'] for c in create.call_args_list],
                         audio_service.WHISPER_MODELS)


class DownloadMediaTests(SimpleTestCase):
    @override_settings(WHATSAPP_ACCESS_TOKEN='tok', WHATSAPP_GRAPH_VERSION='v23.0')
    @patch('chats.whatsapp_cloud.requests.get')
    def test_pide_la_url_y_descarga_con_token(self, get):
        from chats.whatsapp_cloud import download_media
        get.return_value.json.return_value = {'url': 'https://cdn/x', 'mime_type': 'audio/ogg'}
        get.return_value.content = b'abc'
        self.assertEqual(download_media('m1'), (b'abc', 'audio/ogg'))
        self.assertEqual([c.args[0] for c in get.call_args_list],
                         ['https://graph.facebook.com/v23.0/m1', 'https://cdn/x'])
        for c in get.call_args_list:
            self.assertEqual(c.kwargs['headers'], {'Authorization': 'Bearer tok'})


class SendTextTests(SimpleTestCase):
    @override_settings(WHATSAPP_ACCESS_TOKEN='tok', WHATSAPP_PHONE_NUMBER_ID='123',
                       WHATSAPP_GRAPH_VERSION='v23.0')
    @patch('chats.whatsapp_cloud.requests.post')
    def test_envia_a_graph_api(self, post):
        from chats.whatsapp_cloud import send_text
        post.return_value.status_code = 200
        self.assertTrue(send_text('56911111111', 'hola'))
        url = post.call_args.args[0]
        self.assertEqual(url, 'https://graph.facebook.com/v23.0/123/messages')
        self.assertEqual(post.call_args.kwargs['headers'],
                         {'Authorization': 'Bearer tok'})
        self.assertEqual(post.call_args.kwargs['json']['to'], '56911111111')

    @override_settings(WHATSAPP_ACCESS_TOKEN='tok', WHATSAPP_PHONE_NUMBER_ID='123',
                       WHATSAPP_GRAPH_VERSION='v23.0')
    @patch('chats.whatsapp_cloud.requests.post')
    def test_usa_phone_number_id_explicito(self, post):
        from chats.whatsapp_cloud import send_text
        post.return_value.status_code = 200
        self.assertTrue(send_text('569', 'hola', phone_number_id='777'))
        self.assertEqual(post.call_args.args[0], 'https://graph.facebook.com/v23.0/777/messages')

    @override_settings(WHATSAPP_ACCESS_TOKEN='', WHATSAPP_PHONE_NUMBER_ID='')
    @patch('chats.whatsapp_cloud.requests.post')
    def test_sin_credenciales_no_envia(self, post):
        from chats.whatsapp_cloud import send_text
        with self.assertLogs('chats.whatsapp_cloud', level='WARNING'):
            self.assertFalse(send_text('569', 'hola'))
        post.assert_not_called()


class PrivacyPageTests(SimpleTestCase):
    def test_politica_publica(self):
        r = self.client.get('/privacidad/')
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'Política de privacidad')

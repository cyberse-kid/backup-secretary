import hashlib
import hmac
import json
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

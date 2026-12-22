import io
import json
import logging
from unittest import mock

from django.test import SimpleTestCase

from core.logging import JsonFormatter, RequestIdFilter, request_id_var


@mock.patch('django.db.backends.base.base.BaseDatabaseWrapper.cursor',
            side_effect=Exception('sin bd'))
@mock.patch('core.mongo.get_db', side_effect=Exception('sin mongo'))
class RequestIdMiddlewareTests(SimpleTestCase):
    def test_genera_request_id(self, *_):
        resp = self.client.get('/api/health/')
        rid = resp['X-Request-ID']
        self.assertRegex(rid, r'^[0-9a-f]{32}$')

    def test_respeta_id_valido(self, *_):
        resp = self.client.get('/api/health/', HTTP_X_REQUEST_ID='abc-123')
        self.assertEqual(resp['X-Request-ID'], 'abc-123')

    def test_rechaza_id_invalido(self, *_):
        for bad in ('a b;c', 'x' * 65, '<script>'):
            resp = self.client.get('/api/health/', HTTP_X_REQUEST_ID=bad)
            self.assertNotEqual(resp['X-Request-ID'], bad)
            self.assertRegex(resp['X-Request-ID'], r'^[0-9a-f]{32}$')

    def test_log_sin_query_string_y_resetea_contexto(self, *_):
        with self.assertLogs('request', level='INFO') as cm:
            self.client.get('/api/health/?secret=valor-secreto', HTTP_X_REQUEST_ID='rid1')
        rec = cm.records[0]
        self.assertEqual(rec.path, '/api/health/')
        self.assertEqual(rec.method, 'GET')
        self.assertNotIn('valor-secreto', json.dumps(rec.__dict__, default=str))
        self.assertIsNone(request_id_var.get())


class JsonFormatterTests(SimpleTestCase):
    def _logger(self):
        stream = io.StringIO()
        handler = logging.StreamHandler(stream)
        handler.setFormatter(JsonFormatter())
        handler.addFilter(RequestIdFilter())
        log = logging.getLogger('core.test_json')
        log.handlers = [handler]
        log.propagate = False
        log.setLevel(logging.INFO)
        return log, stream

    def test_json_con_request_id_y_extra(self):
        log, stream = self._logger()
        token = request_id_var.set('rid-42')
        try:
            log.info('hola %s', 'mundo', extra={'foo': 1, 'bad': object()})
        finally:
            request_id_var.reset(token)
        data = json.loads(stream.getvalue())
        self.assertEqual(data['msg'], 'hola mundo')
        self.assertEqual(data['request_id'], 'rid-42')
        self.assertEqual(data['level'], 'INFO')
        self.assertEqual(data['logger'], 'core.test_json')
        self.assertEqual(data['foo'], 1)
        self.assertNotIn('bad', data)
        self.assertIn('ts', data)

    def test_excepcion_y_request_id_nulo(self):
        log, stream = self._logger()
        try:
            1 / 0
        except ZeroDivisionError:
            log.exception('fallo')
        data = json.loads(stream.getvalue())
        self.assertIsNone(data['request_id'])
        self.assertIn('ZeroDivisionError', data['exc'])


class AzureWarmupMiddlewareTests(SimpleTestCase):
    def test_sonda_con_host_interno_responde_200(self):
        resp = self.client.get('/robots933456.txt', HTTP_HOST='169.254.129.2:8000')
        self.assertEqual(resp.status_code, 200)

    def test_otro_path_con_host_interno_sigue_rechazado(self):
        resp = self.client.get('/privacidad/', HTTP_HOST='169.254.129.2:8000')
        self.assertEqual(resp.status_code, 400)

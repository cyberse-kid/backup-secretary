import logging
import re
import time
import uuid

from django.http import HttpResponse

from core.logging import request_id_var

logger = logging.getLogger('request')

REQUEST_ID_HEADER = 'X-Request-ID'
_VALID_ID = re.compile(r'^[A-Za-z0-9-]{1,64}$')


AZURE_WARMUP_PATH = '/robots933456.txt'


class AzureWarmupMiddleware:
    """
    Azure App Service sondea la app en /robots933456.txt con un Host interno
    (169.254.x.x) que no está en ALLOWED_HOSTS. Se responde 200 antes de que
    Django valide el Host, para no llenar el log de errores DisallowedHost.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.path == AZURE_WARMUP_PATH:
            return HttpResponse('', content_type='text/plain')
        return self.get_response(request)


class RequestIdMiddleware:
    """
    Asigna un request id (el entrante X-Request-ID si es válido, o uno nuevo),
    lo deja en el ContextVar, lo devuelve en la respuesta y registra una línea
    por request. Nunca registra cuerpo, query string ni headers.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        incoming = request.META.get('HTTP_X_REQUEST_ID', '')
        request_id = incoming if _VALID_ID.match(incoming) else uuid.uuid4().hex
        token = request_id_var.set(request_id)
        start = time.monotonic()
        status = 500
        try:
            response = self.get_response(request)
            status = response.status_code
            response[REQUEST_ID_HEADER] = request_id
            return response
        finally:
            logger.info(
                'request',
                extra={
                    'method': request.method,
                    'path': request.path,
                    'status': status,
                    'duration_ms': round((time.monotonic() - start) * 1000, 1),
                },
            )
            request_id_var.reset(token)

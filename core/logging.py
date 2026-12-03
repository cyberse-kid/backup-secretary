"""
Logging estructurado: una línea JSON por registro, con request id.
Solo librería estándar.
"""
import contextvars
import json
import logging
from datetime import datetime, timezone

# Request id del request en curso (None fuera de un request).
request_id_var = contextvars.ContextVar('request_id', default=None)

# Atributos estándar de LogRecord: no se emiten como campos extra.
_RESERVED = frozenset(
    logging.LogRecord('', 0, '', 0, '', (), None).__dict__
) | {'message', 'asctime', 'request_id', 'taskName'}


class RequestIdFilter(logging.Filter):
    """Inyecta request_id (desde el ContextVar) en cada registro."""

    def filter(self, record):
        record.request_id = request_id_var.get()
        return True


class JsonFormatter(logging.Formatter):
    """Emite cada registro como una única línea JSON."""

    def format(self, record):
        payload = {
            'ts': datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat(),
            'level': record.levelname,
            'logger': record.name,
            'msg': record.getMessage(),
            'request_id': getattr(record, 'request_id', None) or request_id_var.get(),
        }
        if record.exc_info:
            payload['exc'] = self.formatException(record.exc_info)
        elif record.exc_text:
            payload['exc'] = record.exc_text

        for key, value in record.__dict__.items():
            if key in _RESERVED or key in payload or key.startswith('_'):
                continue
            try:
                json.dumps(value)
            except (TypeError, ValueError):
                continue  # extra no serializable: se omite
            payload[key] = value

        return json.dumps(payload, ensure_ascii=False)

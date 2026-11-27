from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework.permissions import AllowAny

# ÔöÇÔöÇ Salud del servicio ÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇ

class HealthView(APIView):
    """
    GET /api/health/
    Comprueba PostgreSQL y MongoDB con timeouts cortos.
    P├║blico y sin datos sensibles: sirve para detectar si la app puede
    conectarse a sus bases de datos.
    """
    authentication_classes = []
    permission_classes = [AllowAny]

    def get(self, request):
        from django.db import connections

        status = {
            'status': 'ok',
            'postgres': 'ok',
            'mongo': 'ok',
        }
        http_status = 200

        try:
            with connections['default'].cursor() as cursor:
                cursor.execute('SELECT 1')
        except Exception as exc:
            status['postgres'] = 'error'
            status['postgres_error'] = type(exc).__name__
            status['status'] = 'error'
            http_status = 503

        try:
            from core.mongo import get_db
            get_db().client.admin.command('ping')
        except Exception as exc:
            status['mongo'] = 'error'
            status['mongo_error'] = type(exc).__name__
            status['status'] = 'error'
            http_status = 503

        return Response(status, status=http_status)

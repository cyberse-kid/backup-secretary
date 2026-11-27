from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework.parsers import JSONParser
from .base import TenantMixin

# ÔöÇÔöÇ Device Token ÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇ

class RegisterDeviceView(TenantMixin, APIView):
    """
    POST /api/auth/register-device/
    La app Android registra su token FCM al iniciar sesi├│n.
    """
    parser_classes = [JSONParser]

    def post(self, request):
        from chats.models import DeviceToken

        token = request.data.get('fcm_token', '').strip()
        if not token:
            return Response({'error': 'fcm_token requerido'}, status=400)

        try:
            vendedor = request.user.vendedor
        except Exception:
            return Response(
                {'error': 'Usuario sin vendedor asignado'},
                status=400
            )

        DeviceToken.objects.update_or_create(
            vendedor=vendedor,
            defaults={'token': token, 'is_active': True}
        )

        return Response({'status': 'token registrado'})

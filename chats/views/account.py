# chats/views/account.py
from rest_framework.response import Response
from rest_framework.views import APIView

from ..services.clients import password_error


class ChangePasswordView(APIView):
    """
    POST /api/auth/change-password/  {"current_password", "new_password"}
    Cualquier usuario autenticado cambia su propia contraseña.
    """
    def post(self, request):
        current = request.data.get('current_password')
        new = request.data.get('new_password')
        if not isinstance(current, str) or not isinstance(new, str) or not new:
            return Response({'detail': 'current_password y new_password son requeridos'}, status=400)
        user = request.user
        if not user.check_password(current):
            return Response({'detail': 'La contraseña actual no es correcta'}, status=400)
        error = password_error(new, user)
        if error:
            return Response({'detail': error}, status=400)
        user.set_password(new)
        user.save(update_fields=['password'])
        return Response({'detail': 'Contraseña actualizada'})

# core/jwt.py
from rest_framework_simplejwt.serializers import TokenObtainPairSerializer
from rest_framework_simplejwt.views import TokenObtainPairView


class TenantTokenSerializer(TokenObtainPairSerializer):
    @classmethod
    def get_token(cls, user):
        token = super().get_token(user)

        # Intentar obtener el tenant del vendedor asociado
        try:
            token['tenant_id'] = user.vendedor.tenant.slug
            token['tenant_name'] = user.vendedor.tenant.name
        except Exception:
            token['tenant_id'] = 'default'
            token['tenant_name'] = ''

        token['username'] = user.username
        return token


class TenantTokenView(TokenObtainPairView):
    serializer_class = TenantTokenSerializer
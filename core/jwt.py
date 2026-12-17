# core/jwt.py
from rest_framework.exceptions import AuthenticationFailed
from rest_framework_simplejwt.serializers import TokenObtainPairSerializer
from rest_framework_simplejwt.views import TokenObtainPairView


class TenantTokenSerializer(TokenObtainPairSerializer):
    @classmethod
    def get_token(cls, user):
        # Un cliente (no staff) sin organización activa no puede entrar: antes
        # caía al tenant 'default' y veía datos que no eran suyos.
        vendedor = getattr(user, 'vendedor', None)
        tenant = vendedor.tenant if vendedor else None
        if tenant is not None and not tenant.is_active:
            tenant = None
        if tenant is None and not user.is_staff:
            raise AuthenticationFailed(
                'Tu cuenta no tiene una organización activa. Contacta al administrador.'
            )

        token = super().get_token(user)
        token['tenant_id'] = tenant.slug if tenant else 'default'
        token['tenant_name'] = tenant.name if tenant else ''
        token['role'] = 'admin' if user.is_staff else 'client'
        token['username'] = user.username
        return token


class TenantTokenView(TokenObtainPairView):
    serializer_class = TenantTokenSerializer

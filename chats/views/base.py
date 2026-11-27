
class TenantMixin:
    """Extrae el tenant_id del payload JWT en cada request."""
    def get_tenant_id(self):
        return getattr(self.request.auth, 'payload', {}).get('tenant_id', 'default')

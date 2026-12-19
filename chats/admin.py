# chats/admin.py
from django.contrib import admin
from django.contrib.admin import ModelAdmin
from django.db import models as django_models

from core.mongo import col
from .models import Tenant, Vendedor, DeviceToken


@admin.register(Tenant)
class TenantAdmin(admin.ModelAdmin):
    list_display = ('name', 'slug', 'is_active', 'agent_enabled', 'whatsapp_phone_number_id', 'created_at')
    list_filter = ('is_active', 'agent_enabled')
    search_fields = ('name', 'slug')


@admin.register(Vendedor)
class VendedorAdmin(admin.ModelAdmin):
    list_display = ('user', 'tenant', 'phone')
    list_filter = ('tenant',)


@admin.register(DeviceToken)
class DeviceTokenAdmin(admin.ModelAdmin):
    list_display = ('vendedor', 'is_active', 'updated_at')
    list_filter = ('is_active',)


class LeadProxy(django_models.Model):
    """Modelo falso — Django Admin lo registra pero no crea tabla en PostgreSQL."""
    class Meta:
        managed = False  # no genera migración ni tabla
        verbose_name = 'Lead (MongoDB)'
        verbose_name_plural = 'Leads (MongoDB)'


class LeadProxyAdmin(ModelAdmin):
    # Desactivamos las acciones que intentarían hacer queries SQL.
    actions = None
    show_full_result_count = False
    list_display = ('__str__',)

    def get_queryset(self, request):
        # El modelo no tiene tabla en PostgreSQL: devolvemos un QuerySet vacío
        # (no ejecuta SQL) y mostramos los leads reales desde Mongo en la vista.
        return LeadProxy.objects.none()

    # Es solo de lectura.
    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def changelist_view(self, request, extra_context=None):
        # Leemos directamente de Mongo y pasamos al contexto.
        tenant_id = request.GET.get('tenant', None)
        query = {'is_lead': True}
        if tenant_id:
            query['tenant_id'] = tenant_id

        leads = list(
            col('chat_interactions')
            .find(query, {'bot_response': 0})
            .sort('created_at', -1)
            .limit(100)
        )
        for lead in leads:
            lead['_id'] = str(lead['_id'])

        extra_context = extra_context or {}
        extra_context['leads'] = leads
        extra_context['title'] = 'Leads capturados (MongoDB)'
        return super().changelist_view(request, extra_context=extra_context)


admin.site.register(LeadProxy, LeadProxyAdmin)

# chats/models.py
from django.db import models
from django.contrib.auth.models import User


class Tenant(models.Model):
    name       = models.CharField(max_length=200)
    slug       = models.SlugField(unique=True)
    is_active  = models.BooleanField(default=True)
    agent_enabled = models.BooleanField(
        'agente de IA activado', default=False,
        help_text='Plan agente: actívalo solo para clientes que lo contrataron. Apagado = chatbot básico.',
    )
    business_info = models.TextField(
        'información del negocio', blank=True, default='',
        help_text='Servicios, precios, horarios y preguntas frecuentes que el agente consulta para responder.',
    )
    system_prompt = models.TextField(
        'prompt del chatbot', blank=True, default='',
        help_text='Instrucciones del chatbot de este cliente. Vacío = prompt base.',
    )
    whatsapp_phone_number_id = models.CharField(
        'Phone Number ID de WhatsApp', max_length=32, blank=True, default='', db_index=True,
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = 'Organización'

    def __str__(self):
        return self.name


class Vendedor(models.Model):
    user   = models.OneToOneField(User, on_delete=models.CASCADE)
    tenant = models.ForeignKey(Tenant, on_delete=models.CASCADE, related_name='vendedores')
    phone  = models.CharField(max_length=30, blank=True)

    def __str__(self):
        return f"{self.user.get_full_name()} — {self.tenant}"


class DeviceToken(models.Model):
    vendedor   = models.ForeignKey(Vendedor, on_delete=models.CASCADE, related_name='tokens')
    token      = models.CharField(max_length=512, unique=True)
    is_active  = models.BooleanField(default=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"{self.vendedor} — {'activo' if self.is_active else 'inactivo'}"
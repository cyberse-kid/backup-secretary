# core/urls.py
from django.contrib import admin
from django.urls import path
from django.views.generic import TemplateView
from rest_framework_simplejwt.views import TokenObtainPairView, TokenRefreshView

from core.jwt import TenantTokenView
from chats.views import (
    ChatWebhookView,
    AudioTranscribeView,
    LeadListView,
    LeadDetailView,
    LeadStatusView,
    WhatsAppMessageView,
    WhatsAppAudioView,
    ResetChatView,
    HealthView,
    RegisterDeviceView,
    ContactListView,
    ContactPauseView,
    ContactResumeView,
    MetaWebhookView,
)

urlpatterns = [
    # Admin
    path('admin/', admin.site.urls),

    # Política de privacidad pública (la exige Meta para publicar la app)
    path('privacidad/', TemplateView.as_view(template_name='privacidad.html'), name='privacidad'),
    
    #token
    path("api/token/", TokenObtainPairView.as_view(), name="token_obtain_pair"),
    path("api/token/refresh/", TokenRefreshView.as_view(), name="token_refresh"),

    # Auth
    path('api/auth/token/',           TenantTokenView.as_view()),
    path('api/auth/token/refresh/',   TokenRefreshView.as_view()),
    path('api/auth/register-device/', RegisterDeviceView.as_view()),

    # WhatsApp — llamados desde la app Android
    path('api/whatsapp/message/',     WhatsAppMessageView.as_view()),
    path('api/whatsapp/audio/',       WhatsAppAudioView.as_view()),
    path('api/whatsapp/reset/',       ResetChatView.as_view()),
    path('api/whatsapp/webhook/',     MetaWebhookView.as_view(), name='whatsapp-meta-webhook'),
    path('api/health/',             HealthView.as_view()),

    # Leads
    path('api/leads/',                             LeadListView.as_view()),
    path('api/leads/<str:interaction_id>/',        LeadDetailView.as_view()),
    path('api/leads/<str:interaction_id>/status/', LeadStatusView.as_view()),

    # Contactos — pausar/reactivar el bot por contacto
    path('api/contacts/',          ContactListView.as_view()),
    path('api/contacts/pause/',    ContactPauseView.as_view()),
    path('api/contacts/resume/',   ContactResumeView.as_view()),

    # Webhook genérico y audio (testing)
    path('api/webhook/chat/',    ChatWebhookView.as_view()),
    path('api/audio/transcribe/', AudioTranscribeView.as_view()),
]
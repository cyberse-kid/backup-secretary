# core/urls.py
from django.contrib import admin
from django.urls import path
from django.views.generic import TemplateView
from rest_framework_simplejwt.views import TokenRefreshView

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
    ContactMessagesView,
    ContactResetView,
    ContactPauseView,
    ContactResumeView,
    MetaWebhookView,
    DashboardView,
    ChangePasswordView,
    AdminClientListView,
    AdminClientDetailView,
    AdminClientPasswordView,
    AdminClientTestChatView,
    AdminClientAgentView,
    AgentActivityView,
    AdminClientAgendaSettingsView,
    AdminClientAppointmentsView,
    AgendaSettingsView,
    AppointmentDetailView,
    AppointmentListView,
)

urlpatterns = [
    # Admin
    path('admin/', admin.site.urls),

    # Política de privacidad pública (la exige Meta para publicar la app)
    path('privacidad/', TemplateView.as_view(template_name='privacidad.html'), name='privacidad'),
    
    # Auth
    path('api/auth/token/',           TenantTokenView.as_view()),
    path('api/auth/token/refresh/',   TokenRefreshView.as_view()),
    path('api/auth/register-device/', RegisterDeviceView.as_view()),
    path('api/auth/change-password/', ChangePasswordView.as_view()),

    # Administración de clientes (solo staff)
    path('api/admin/clients/',                           AdminClientListView.as_view()),
    path('api/admin/clients/<slug:slug>/',               AdminClientDetailView.as_view()),
    path('api/admin/clients/<slug:slug>/password/',      AdminClientPasswordView.as_view()),
    path('api/admin/clients/<slug:slug>/test-chat/',     AdminClientTestChatView.as_view()),

    path('api/admin/clients/<slug:slug>/agent/',         AdminClientAgentView.as_view()),

    path('api/admin/clients/<slug:slug>/appointments/',  AdminClientAppointmentsView.as_view()),
    path('api/admin/clients/<slug:slug>/appointments/settings/', AdminClientAgendaSettingsView.as_view()),

    # Agenda (settings va antes que el detalle)
    path('api/appointments/',                      AppointmentListView.as_view()),
    path('api/appointments/settings/',             AgendaSettingsView.as_view()),
    path('api/appointments/<str:appointment_id>/', AppointmentDetailView.as_view()),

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
    path('api/agent/activity/',    AgentActivityView.as_view()),
    path('api/dashboard/',         DashboardView.as_view()),
    path('api/contacts/',          ContactListView.as_view()),
    path('api/contacts/messages/', ContactMessagesView.as_view()),
    path('api/contacts/reset/',    ContactResetView.as_view()),
    path('api/contacts/pause/',    ContactPauseView.as_view()),
    path('api/contacts/resume/',   ContactResumeView.as_view()),

    # Webhook genérico y audio (testing)
    path('api/webhook/chat/',    ChatWebhookView.as_view()),
    path('api/audio/transcribe/', AudioTranscribeView.as_view()),
]
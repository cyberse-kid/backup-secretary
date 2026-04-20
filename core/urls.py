# core/urls.py
from django.contrib import admin
from django.urls import path
from rest_framework_simplejwt.views import TokenObtainPairView, TokenRefreshView
from chats.views import ChatWebhookView, AudioTranscribeView, LeadListView

urlpatterns = [
    path('admin/',                    admin.site.urls),
    path('api/auth/token/',           TokenObtainPairView.as_view()),
    path('api/auth/token/refresh/',   TokenRefreshView.as_view()),
    path('api/webhook/chat/',         ChatWebhookView.as_view()),
    path('api/audio/transcribe/',     AudioTranscribeView.as_view()),
    path('api/leads/',                LeadListView.as_view()),
]
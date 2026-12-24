# chats/views/__init__.py
#
# Fachada del paquete de vistas. Conserva la API publica anterior
# (`from chats.views import X`) para no tocar core/urls.py ni los tests.
#
# La logica de comandos, telefonos y pausas vive en
# chats/services/control.py.

from ..services.control import (
    _normalize,
    _is_outgoing,
    _ignored_payload,
    _duplicate_payload,
    _dedupe_id,
    _parse_reset_command,
    _reset_password_configured,
    _reset_password_ok,
    _reset_payload,
    _truthy,
    _parse_control_command,
    _phone_key,
    _display_phone,
    _contact_key,
    _remember_reply,
    _contact_keys,
    _is_contact_paused,
    _pause_current_contact,
    _resume_current_contact,
    _control_password,
    _control_password_ok,
    _split_phone_and_password,
    _split_optional_phone_and_password,
    _reset_sessions_for_phone,
    _admin_help_text,
    _control_payload,
    _paused_payload,
    _OUTGOING_FLAGS,
    _RESET_COMMAND_RE,
    _CONTROL_COMMANDS,
    _CONTROL_COMMAND_RE,
)
from .base import TenantMixin
from .account import ChangePasswordView
from .admin_clients import (
    AdminClientListView,
    AdminClientDetailView,
    AdminClientPasswordView,
    AdminClientTestChatView,
)
from .agent import (
    AdminClientAgentView,
    AgentActivityView,
)
from .appointments import (
    AdminClientAgendaSettingsView,
    AdminClientAppointmentsView,
    AgendaSettingsView,
    AppointmentDetailView,
    AppointmentListView,
)
from .audio import (
    AudioTranscribeView,
)
from .contacts import (
    ContactListView,
    ContactMessagesView,
    ContactPauseView,
    ContactResetView,
    ContactResumeView,
)
from .dashboard import (
    DashboardView,
)
from .devices import (
    RegisterDeviceView,
)
from .health import (
    HealthView,
)
from .leads import (
    LeadListView,
    LeadDetailView,
    LeadStatusView,
)
from .meta_webhook import (
    MetaWebhookView,
)
from .reset import (
    ResetChatView,
)
from .webhook import (
    ChatWebhookView,
    WhatsAppMessageView,
    WhatsAppAudioView,
)

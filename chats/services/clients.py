# chats/services/clients.py
# Alta de clientes (Tenant + User + Vendedor). Lo usan el endpoint de admin y
# el comando create_client. Lanza ValueError con un mensaje en español.
from django.contrib.auth.models import User
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.validators import validate_slug
from django.db import IntegrityError, transaction

from ..models import Tenant, Vendedor


def password_error(password, user=None):
    """Mensaje (str) si la contraseña no pasa validate_password; None si es válida."""
    try:
        validate_password(password, user)
    except ValidationError as e:
        return ' '.join(e.messages)
    return None


def create_client_account(name, slug, username, password, agent_enabled=False,
                          business_info='', system_prompt=''):
    name, slug, username = (name or '').strip(), (slug or '').strip(), (username or '').strip()
    if not name or not slug or not username:
        raise ValueError('name, slug y username son requeridos')
    try:
        validate_slug(slug)
    except ValidationError:
        raise ValueError('slug inválido: usa letras, números, guiones y guion bajo')
    if Tenant.objects.filter(slug=slug).exists():
        raise ValueError('Ya existe un cliente con ese slug')
    if User.objects.filter(username__iexact=username).exists():
        raise ValueError('Ya existe un usuario con ese nombre')
    error = password_error(password, User(username=username))
    if error:
        raise ValueError(error)

    try:
        with transaction.atomic():
            tenant = Tenant.objects.create(
                name=name, slug=slug, agent_enabled=bool(agent_enabled),
                business_info=business_info or '', system_prompt=system_prompt or '',
            )
            user = User.objects.create_user(username=username, password=password)
            Vendedor.objects.create(user=user, tenant=tenant)
    except IntegrityError:  # carrera entre dos altas simultáneas
        raise ValueError('Ya existe un cliente o usuario con esos datos')
    return tenant

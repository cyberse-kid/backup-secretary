# chats/management/commands/create_client.py
# Crea un cliente (Tenant + User + Vendedor) con contraseña aleatoria que se
# guarda SOLO en un archivo; nunca se imprime.
import os
import secrets
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from chats.services.clients import create_client_account


class Command(BaseCommand):
    help = 'Crea un cliente y guarda su contraseña generada en un archivo (.secrets/<username>.txt)'

    def add_arguments(self, parser):
        parser.add_argument('--slug', required=True)
        parser.add_argument('--name', required=True)
        parser.add_argument('--username', required=True)
        parser.add_argument('--agent', action='store_true', help='Activa el plan agente')
        parser.add_argument('--password-file', help='Ruta del archivo de la contraseña')

    def handle(self, *args, **o):
        path = Path(o['password_file'] or Path(settings.BASE_DIR) / '.secrets' / f"{o['username']}.txt")
        if path.exists():
            raise CommandError(f'{path} ya existe; no se toca nada')

        password = secrets.token_urlsafe(16)
        path.parent.mkdir(parents=True, exist_ok=True)
        # Se escribe antes de crear la cuenta: así nunca queda una cuenta sin contraseña conocida.
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            f.write(password + '\n')
        try:
            create_client_account(o['name'], o['slug'], o['username'], password,
                                  agent_enabled=o['agent'])
        except ValueError as e:
            path.unlink()
            raise CommandError(str(e))
        self.stdout.write(f"Cliente '{o['slug']}' creado (usuario {o['username']}). Contraseña en {path}")

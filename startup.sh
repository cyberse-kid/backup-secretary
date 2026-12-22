#!/usr/bin/env bash
# Startup de Azure App Service (Linux) para backup-secretary.
set -e

echo "==> Aplicando migraciones"
python manage.py migrate --noinput

echo "==> Recolectando archivos estáticos (admin, DRF, etc.)"
python manage.py collectstatic --noinput

echo "==> Creando índices de MongoDB"
python manage.py create_indexes || true

# Crea el superusuario del admin si configuraste estas Application Settings:
#   DJANGO_SUPERUSER_USERNAME, DJANGO_SUPERUSER_EMAIL, DJANGO_SUPERUSER_PASSWORD
if [ -n "$DJANGO_SUPERUSER_PASSWORD" ] && [ -n "$DJANGO_SUPERUSER_USERNAME" ]; then
  echo "==> Verificando superusuario del admin"
  python manage.py createsuperuser --noinput || true
fi

echo "==> Iniciando recordatorios de citas"
# Si el proceso muere, se levanta de nuevo.
(while true; do python manage.py send_reminders --loop || true; sleep 60; done) &

echo "==> Iniciando Gunicorn"
exec gunicorn \
  --bind="0.0.0.0:${PORT:-${WEBSITES_PORT:-8000}}" \
  --workers="${GUNICORN_WORKERS:-2}" \
  --timeout=600 \
  core.wsgi:application

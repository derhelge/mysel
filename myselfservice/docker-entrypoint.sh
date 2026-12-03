#!/bin/bash
set -e

# Bereitschaftsmarker: wird erst nach dem Setup gesetzt (siehe Healthcheck in docker-compose.dev.yml)
rm -f /tmp/ready

# Migrationen ausführen
python manage.py migrate

# Superuser erstellen (nur wenn noch keiner existiert)
if python manage.py shell -c "from django.contrib.auth import get_user_model; User = get_user_model(); exit(User.objects.filter(is_superuser=True).exists())"; then
    python manage.py createsuperuser --noinput
fi

python manage.py create_dovecot_users_view
python manage.py setup_tbl_publications
touch /tmp/ready
exec "$@"
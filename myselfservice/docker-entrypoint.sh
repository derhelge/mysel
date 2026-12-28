#!/bin/bash
set -e

# Bereitschaftsmarker: wird erst nach dem Setup gesetzt (siehe Healthcheck in docker-compose.dev.yml)
rm -f /tmp/ready

# Migrationen ausführen
python manage.py migrate

python manage.py create_dovecot_users_view
python manage.py setup_tbl_publications
touch /tmp/ready
exec "$@"
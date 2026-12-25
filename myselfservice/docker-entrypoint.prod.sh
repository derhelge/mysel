#!/bin/bash
set -e

# Migrationen ausführen
python manage.py migrate


python manage.py collectstatic --noinput

python manage.py setup_tbl_publications
exec "$@"
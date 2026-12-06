#!/usr/bin/env bash
# Build step for a hosting platform (Render, Railway, Koyeb, ...).
set -o errexit
pip install -r requirements.txt
python manage.py collectstatic --no-input
python manage.py migrate --no-input

# First Super Admin, for hosts without a shell (set both variables; skipped once it exists).
if [ -n "${DJANGO_SUPERUSER_EMAIL:-}" ] && [ -n "${DJANGO_SUPERUSER_PASSWORD:-}" ]; then
  python manage.py createsuperuser --no-input || echo "Super admin not created (it probably exists already)."
fi

# Optional demo data on an empty database: set SEED_DEMO=True and SEED_DEMO_PASSWORD.
if [ "${SEED_DEMO:-}" = "True" ] && [ -n "${SEED_DEMO_PASSWORD:-}" ]; then
  python manage.py seed_demo --force --password "$SEED_DEMO_PASSWORD" || echo "Demo data skipped (database not empty)."
fi

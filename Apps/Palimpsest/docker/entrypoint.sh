#!/bin/sh
#
# Boot sequence for the API container. The old stack had no entrypoint at all --
# it installed netcat-openbsd as though one were planned, then never wrote it --
# so waiting for the database, migrating and collecting static were all manual.
set -eu

: "${POSTGRES_HOST:?POSTGRES_HOST is required}"
: "${POSTGRES_PORT:=5432}"
: "${PALIMPSEST_DB_MODE:=own}"

# --- wait for the database --------------------------------------------------
#
# Belt and braces alongside compose's condition: service_healthy. The Postgres
# image's first boot runs initdb, briefly accepts connections, then restarts --
# and service_healthy can hand you exactly that window.
#
# This authenticates; it does not merely open a socket. A socket probe is happy
# with a Postgres that rejects every login, and in shared mode a refused login
# is the single likeliest failure -- so the probe distinguishes "not up yet"
# (wait) from "answered and refused us" (stop now, out loud). See
# service/dbwait.py. Boot must not continue past this: a container that reaches
# gunicorn with no usable database just serves 503s from /api/health/ with the
# reason nowhere in the log.
python -m service.dbwait

# --- migrate, unless we are a guest in someone else's database --------------
if [ "${PALIMPSEST_DB_MODE}" = "shared" ]; then
    echo "entrypoint: PALIMPSEST_DB_MODE=shared -- this is the OLD PRODUCTION database."
    echo "entrypoint: skipping migrate. That database belongs to the old Django too,"
    echo "entrypoint: and our migration history is meaningless in it."
    echo "entrypoint: (manage.py migrate also refuses outright in this mode.)"
else
    echo "entrypoint: running migrations"
    python manage.py migrate --noinput
fi

echo "entrypoint: collecting static files"
python manage.py collectstatic --noinput --clear

# Only in non-debug: surfaces the deployment warnings worth reading before they
# matter, and fails the boot on an actual error rather than a warning.
if [ "${DJANGO_DEBUG:-0}" = "0" ]; then
    python manage.py check --deploy --fail-level ERROR || true
fi

echo "entrypoint: starting: $*"
exec "$@"

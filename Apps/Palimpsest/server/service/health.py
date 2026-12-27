"""
Liveness endpoint.

Exists so docker compose can gate nginx on `condition: service_healthy` and mean
something by it: the container answering here has booted Django, loaded settings
and reached the database. "The process started" is a much weaker claim and was
all the old stack's start-order depends_on could offer.

Deliberately unauthenticated -- it exposes nothing a port scan would not already
reveal -- and deliberately cheap, since it runs every few seconds forever.

A failure here is LOGGED as well as returned. Django's own request logger only
says "Service Unavailable: /api/health/", which tells you nothing you did not
already know from the healthcheck going red; the reason lives in the response
body, and nobody reads the body of a healthcheck. So the reason goes to the log
too, where `docker compose logs api` will show it.

It also reports when the background runner last ticked, read from the heartbeat
file on the shared `runstate` volume. **This is a report, not a verdict**: a
stack with no runner is a perfectly healthy stack, so a missing heartbeat says
`"running": false` and keeps the 200. Only the database decides the status code.
That is deliberate -- gating nginx on `service_healthy` must not come to mean
"and a runner is up", or stopping the runner to save money would take the site
down with it.
"""

import logging

from django.conf import settings
from django.db import connection
from rest_framework import status
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from service.runner import heartbeat
from service.runner.config import from_environment

logger = logging.getLogger(__name__)


def runner_report():
    """
    When the runner last ticked, from the heartbeat file.

    One `open` of a file that holds a timestamp: no database, no lock, and no
    dependency on the runner being in this container -- which is the point,
    since it is not. The volume is mounted read-only here, so this cannot
    accidentally become a second writer of the heartbeat.
    """
    config = from_environment()
    moment, age = heartbeat.read(config.heartbeat_path())
    if moment is None:
        return {
            "running": False,
            "last_tick": None,
            "age_seconds": None,
            "stale": False,
        }
    return {
        "running": age <= config.heartbeat_stale_seconds,
        "last_tick": moment.isoformat(),
        "age_seconds": round(age, 1),
        "stale": age > config.heartbeat_stale_seconds,
    }


class HealthView(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []

    def get(self, request):
        try:
            with connection.cursor() as cursor:
                cursor.execute("SELECT 1")
                cursor.fetchone()
        except Exception as exc:  # noqa: BLE001 - any failure is unhealthy
            # One flattened line, with where it was pointed: libpq messages are
            # multi-line, and "which host did it even try" is half the answer.
            database = settings.DATABASES["default"]
            logger.error(
                "health: database unreachable (%s@%s:%s/%s, db_mode=%s): %s",
                database["USER"],
                database["HOST"],
                database["PORT"],
                database["NAME"],
                settings.PALIMPSEST_DB_MODE,
                " ".join(str(exc).split()),
            )
            return Response(
                {"status": "unhealthy", "database": str(exc)},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )

        return Response(
            {
                "status": "ok",
                "backend": "vault",
                "db_mode": settings.PALIMPSEST_DB_MODE,
                "revision": settings.PALIMPSEST_REVISION or None,
                "runner": runner_report(),
            }
        )

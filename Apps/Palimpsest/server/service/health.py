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
"""

import logging

from django.conf import settings
from django.db import connection
from rest_framework import status
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

logger = logging.getLogger(__name__)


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
            }
        )

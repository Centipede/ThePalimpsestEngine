"""
Backend identity header.

The Vue app sends the same URLs to the old server and to this one (the legacy
prefixes are rewritten in the proxy, not here), which makes "which backend am I
actually talking to?" surprisingly hard to answer from the browser -- and that
question comes up constantly while the migration is in progress.

So every response carries a header the old server does not have. Its presence is
the proof that a request reached this backend; one glance at the Network tab,
and no change to the frontend to get it.
"""

from django.conf import settings


class BackendIdentityMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        response["X-Palimpsest-Backend"] = "vault"
        response["X-Palimpsest-Db-Mode"] = settings.PALIMPSEST_DB_MODE
        if settings.PALIMPSEST_REVISION:
            response["X-Palimpsest-Revision"] = settings.PALIMPSEST_REVISION
        return response

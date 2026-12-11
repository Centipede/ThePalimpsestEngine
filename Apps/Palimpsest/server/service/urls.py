"""
Root URL configuration.

There is exactly ONE mount per app, at the canonical scheme:

    /api/vault/...     the library
    /api/study/...     the study side

No version segment -- dropped deliberately for a single-household project whose
API changes freely.

The Vue app still sends the older /testbooks/api/v1/... and /teststudy/api/v1/...
paths. Those are NOT mounted here. They are rewritten to the canonical form in
the proxy layer instead -- docker/config/snippets/legacy-aliases.conf for nginx,
and the dev proxy in Apps/Palimpsest-Web/vite.config.ts -- so that no legacy
URL appears anywhere under server/ and this backend never grows a dependency on
the legacy URL scheme.

(The legacy *table* names are a separate matter and do appear, in vault/models.py
and its initial migration. That is deliberate and is what makes the shared
database phase possible -- see section 2 of the same document. So
`grep -r testbooks server/` is not empty; what is empty is the set of legacy
routes.)

All 50 distinct URLs the frontend holds map by pure prefix substitution, which is
what makes that possible. See Documentation/Planning/BackendMigration.md section 3.
"""

from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import include, path

from service.health import HealthView

urlpatterns = [
    # NOT /admin/: the Vue app owns that path -- src/router/router.ts routes
    # /admin plus four children (facets, facets/:id, findings,
    # topic-assignments) to its own staff screens, and it is in production use.
    # Django's admin is the newcomer here, so Django's admin moves.
    path("django-admin/", admin.site.urls),
    path(
        "api/",
        include(
            [
                path("health/", HealthView.as_view(), name="health"),
                path("vault/", include("vault.urls")),
                path("study/", include("study.urls")),
            ]
        ),
    ),
]

if settings.DEBUG:
    # In the container nginx serves both of these; this is only for running
    # manage.py runserver directly.
    urlpatterns += static(settings.STATIC_URL, document_root=settings.STATIC_ROOT)
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)

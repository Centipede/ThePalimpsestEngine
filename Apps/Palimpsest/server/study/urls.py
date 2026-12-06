"""
Study routes, mounted once at /api/study/.

Empty but for the not-migrated catch-all, which answers 501 with the requested
path so that a study endpoint the frontend asks for is visibly "not here yet"
rather than an opaque 404.
"""

from django.urls import path

from vault.compat import NotMigratedView

urlpatterns = [
    path("", NotMigratedView.as_view(), name="study-root-not-migrated"),
    path("<path:unmatched>", NotMigratedView.as_view(), name="study-not-migrated"),
]

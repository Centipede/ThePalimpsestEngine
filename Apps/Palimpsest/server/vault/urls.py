"""
Library routes, mounted once at /api/vault/.

Resource names are singular (author, topic, book) to match what the Vue app
already sends through the proxy rewrite. No version segment.
"""

from django.urls import include, path
from rest_framework.routers import DefaultRouter

from vault import views
from vault.auth import ObtainAuthTokenAndInfo
from vault.compat import FacetQueryStubView, NotMigratedView

router = DefaultRouter()
router.register(r"author", views.AuthorViewSet, basename="author")
router.register(r"topic", views.TopicViewSet, basename="topic")
router.register(r"book", views.BookViewSet, basename="book")

urlpatterns = [
    path("auth/", ObtainAuthTokenAndInfo.as_view(), name="auth"),
    # Stub, see vault/compat.py. Must precede the router only to be safe; the
    # router does not claim this name.
    path("facet-query/", FacetQueryStubView.as_view(), name="facet-query-stub"),
    path("", include(router.urls)),
    # Last: anything under /api/vault/ that is not migrated yet answers 501 with
    # its own path, rather than an HTML 404 that looks like a routing bug.
    path("<path:unmatched>", NotMigratedView.as_view(), name="not-migrated"),
]

"""
Every compatibility shim in this backend, and nothing else.

The Vue app is in daily production use against the old server, and it expects a
handful of things this backend does not have yet. Rather than scatter stubs with
TODO comments through serializers.py and views.py -- where they would outlive
their own truth and become indistinguishable from real features -- all of them
live here.

**Deleting this file is the end of the migration.** The file is the todo list.

Nothing here should ever grow logic. If a stub needs logic, it has stopped being
a stub and belongs in a real module.

Contents, and what each one is standing in for:

  facet_applications_cascaded
      Serialized as a constant []. Real implementation needs FacetQuery and
      FacetApplication, which are not migrated. All three readers in the
      frontend already use `?? []` (utils/bookFacets.ts, useFacetExpectations.ts,
      SectionDetailView.vue), so this could be omitted entirely -- it is emitted
      only so an old-vs-new payload diff comes out clean.

  FacetQueryStubView
      GET /api/vault/facet-query/ -> []. BookListView calls this on Study Home
      mount. The facets store swallows the error into its own `error` field,
      which BookListView does not read, so a 404 is merely a console line and
      missing facet chips -- but a clean console is worth four lines.

  NotMigratedView
      A catch-all returning 501 with the path, instead of Django's HTML 404, so
      "this endpoint is not migrated yet" is legible in DevTools rather than
      indistinguishable from a routing mistake.
"""

from rest_framework import serializers, status
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView


class ConstantListField(serializers.Field):
    """A read-only field that is always the same empty list."""

    def __init__(self, **kwargs):
        kwargs.setdefault("read_only", True)
        super().__init__(**kwargs)

    def get_attribute(self, instance):
        # Never touch the model: there is no attribute behind this.
        return None

    def to_representation(self, value):
        return []


class FacetQueryStubView(APIView):
    """Stands in for the facet-query collection until facets are migrated."""

    def get(self, request):
        return Response([])


class NotMigratedView(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []

    def _answer(self, request, *args, **kwargs):
        return Response(
            {
                "error": f"not migrated: {request.path}",
                "detail": (
                    "This endpoint still lives on the old backend. See "
                    "Documentation/Planning/BackendMigration.md."
                ),
            },
            status=status.HTTP_501_NOT_IMPLEMENTED,
        )

    get = _answer
    post = _answer
    put = _answer
    patch = _answer
    delete = _answer

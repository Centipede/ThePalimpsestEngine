"""
The facet editor's endpoints.

`FacetQuery` is a question the corpus can be asked; `FacetApplication` is one
place that question is switched on. Both are full CRUD because the staff screen
edits them.

`populate` is the odd one: the only endpoint in `vault` that asks a language
model **inside the request**. It belongs here rather than behind the runner
because there is nothing to queue -- the records it writes are the facet's own
fields, and the person who pressed the button is looking at them. It answers with
the facet itself, which is what the editor replaces its copy with.
"""

import logging

from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.viewsets import ModelViewSet

from service import answering
from vault.models import FacetApplication, FacetQuery
from vault.serializers import FacetApplicationSerializer, FacetQuerySerializer
from vault.tools.generating.facetqueries import populate_facet_queries

logger = logging.getLogger(__name__)


class FacetQueryViewSet(ModelViewSet):
    queryset = FacetQuery.objects.all().prefetch_related("facetapplications").order_by(
        "name"
    )
    serializer_class = FacetQuerySerializer

    def get_serializer_context(self):
        context = super().get_serializer_context()
        # ?stats=1 costs two counting queries per facet, so it is never on by
        # default: the detail screen asks, the list does not.
        if self.request.query_params.get("stats") == "1":
            context["stats"] = True
        return context

    @action(detail=True, methods=["post"])
    def populate(self, request, pk=None):
        """
        Draft the queries this facet is missing, in every language the library
        holds. One call per language, and **only the fields that are empty** --
        a prompt somebody edited by hand is not a gap.

        Three answers, because the three cases are genuinely different:

          * **400** -- there is no prose description to draft from. The facet is
            the input here, and this one is a mistake the editor can fix.
          * **502** -- every language failed. Nothing was written, and saying so
            is better than handing back an unchanged facet that looks like a
            no-op.
          * **200** -- the facet, drafted as far as it got. A language that
            failed while another succeeded is reported in `populate_errors`
            beside it, so a partial result is visible rather than silent.
        """
        facet = self.get_object()

        try:
            written, errors = populate_facet_queries(facet)
        except ValueError as exc:
            return Response({"error": str(exc)}, status=400)
        except answering.ProviderUnavailable as exc:
            # No key, or no provider: not this facet's fault and not a 400.
            return Response({"error": str(exc)}, status=503)

        if errors and not written:
            return Response(
                {
                    "error": "No queries could be drafted.",
                    "detail": errors,
                },
                status=502,
            )

        facet.refresh_from_db()
        data = self.get_serializer(facet).data
        if errors:
            data = dict(data)
            data["populate_errors"] = errors
        return Response(data)


class FacetApplicationViewSet(ModelViewSet):
    queryset = FacetApplication.objects.all().order_by("id")
    serializer_class = FacetApplicationSerializer

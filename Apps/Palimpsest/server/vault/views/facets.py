"""
The facet editor's two endpoints.

`FacetQuery` is a question the corpus can be asked; `FacetApplication` is one
place that question is switched on. Both are full CRUD because the staff screen
edits them; `populate`, which asks a model to draft a facet's prompts from its
prose description, is not here -- see vault/urls.py.
"""

from rest_framework.viewsets import ModelViewSet

from vault.models import FacetApplication, FacetQuery
from vault.serializers import FacetApplicationSerializer, FacetQuerySerializer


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


class FacetApplicationViewSet(ModelViewSet):
    queryset = FacetApplication.objects.all().order_by("id")
    serializer_class = FacetApplicationSerializer

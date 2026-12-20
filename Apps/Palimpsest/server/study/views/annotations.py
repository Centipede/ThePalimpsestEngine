"""The highlighter palette."""

from rest_framework.viewsets import ModelViewSet

from study.models import AnnotationPurpose
from study.serializers import AnnotationPurposeSerializer


class AnnotationPurposeViewSet(ModelViewSet):
    """
    /annotation/purpose and /annotation/purpose/<pk>/

    The one study resource with no owner: the palette is the household's, not a
    reader's, and the old server had it that way too. The Vue app only reads the
    list -- the annotations store fetches it once -- but the editing verbs are
    kept, because the palette has to be editable from somewhere and the Django
    admin is not where a reader picks colours.
    """

    queryset = AnnotationPurpose.objects.all().order_by("order_key")
    serializer_class = AnnotationPurposeSerializer

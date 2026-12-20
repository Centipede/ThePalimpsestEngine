"""Questions and answers, and their references."""

from rest_framework.viewsets import ModelViewSet

from study.models import QuestionAnswer, QuestionAnswerRef
from study.serializers import QuestionAnswerRefSerializer, QuestionAnswerSerializer


class QuestionAnswerViewSet(ModelViewSet):
    """/question-answer/ and /question-answer/<pk>/"""

    serializer_class = QuestionAnswerSerializer

    def get_queryset(self):
        return QuestionAnswer.objects.filter(
            owned_by=self.request.user
        ).prefetch_related("references")

    def perform_create(self, serializer):
        serializer.save(owned_by=self.request.user)


class QuestionAnswerRefViewSet(ModelViewSet):
    """
    /question-answer-ref/<pk>/

    Flat rather than nested, as the old server had it. The Vue app reaches it in
    one place only -- pinning a reference from the workspace header -- and it has
    the reference id but not always its parent's, which is why this is addressed
    directly.
    """

    serializer_class = QuestionAnswerRefSerializer

    def get_queryset(self):
        return QuestionAnswerRef.objects.filter(
            of_questionanswer__owned_by=self.request.user
        ).select_related("of_questionanswer")

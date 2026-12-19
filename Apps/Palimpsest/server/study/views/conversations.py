"""
Conversations, turns and references.

Every write that needed a language model is a 501 route in urls.py rather than an
action here, which is the same discipline vault/urls.py follows: a staff or
reader button that cannot work says what it needs, instead of returning an empty
or invented answer. What remains is real and complete -- reading a conversation,
renaming it, editing a turn's caption, pinning a reference, deleting the lot.
"""

from rest_framework.exceptions import PermissionDenied
from rest_framework.viewsets import ModelViewSet

from study.models import Conversation, ConversationRef, ConversationTurn
from study.serializers import (
    ConversationRefSerializer,
    ConversationSerializer,
    ConversationTurnSerializer,
)


class ConversationViewSet(ModelViewSet):
    """/conversation/ and /conversation/<pk>/"""

    serializer_class = ConversationSerializer

    def get_queryset(self):
        return Conversation.objects.filter(
            owned_by=self.request.user
        ).prefetch_related("turns", "references")

    def perform_create(self, serializer):
        serializer.save(owned_by=self.request.user)


class ConversationTurnViewSet(ModelViewSet):
    """
    /conversation-turn/ and /conversation-turn/<pk>/

    The ownership check on create is not redundant with the queryset filter: the
    queryset governs which turns can be read or changed, while `of_conversation`
    on a create names a conversation that has not been fetched through it. Both
    are needed, and the old server had both.
    """

    serializer_class = ConversationTurnSerializer

    def get_queryset(self):
        return ConversationTurn.objects.filter(
            of_conversation__owned_by=self.request.user
        )

    def perform_create(self, serializer):
        conversation = serializer.validated_data.get("of_conversation")
        if conversation is None or conversation.owned_by != self.request.user:
            raise PermissionDenied("You do not own this conversation.")
        serializer.save()


class ConversationRefViewSet(ModelViewSet):
    """
    /conversation-ref/<pk>/

    Flat, for the same reason as QuestionAnswerRefViewSet: the workspace header
    pins a reference it holds by id.
    """

    serializer_class = ConversationRefSerializer

    def get_queryset(self):
        return ConversationRef.objects.filter(
            of_conversation__owned_by=self.request.user
        ).select_related("of_conversation")

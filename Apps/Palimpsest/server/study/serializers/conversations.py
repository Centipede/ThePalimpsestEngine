"""Conversations, their turns, and their references."""

from rest_framework import serializers

from study.models import Conversation, ConversationRef, ConversationTurn
from study.serializers.queries import OptionalQueryMixin
from study.serializers.references import (
    LibraryReferenceSerializer,
    NestedReferencesMixin,
)


class ConversationRefSerializer(LibraryReferenceSerializer):
    parent_field = "of_conversation"

    class Meta:
        model = ConversationRef
        fields = [
            "id",
            "title",
            "is_pinned",
            "order_key",
            "of_conversation",
            "in_book",
            "in_book_mn",
            "on_page",
            "in_section",
            "in_section_pf",
            "in_block",
            "in_block_pi",
        ]
        extra_kwargs = {
            "of_conversation": {"required": False},
        }


class ConversationTurnSerializer(OptionalQueryMixin, serializers.ModelSerializer):
    """
    One turn.

    The only thing the Vue app writes here is a note -- WorkspaceFoldableSection
    PATCHes `question_note` or `answer_note` when a reader edits the caption of a
    folded turn. The two summarizing actions fill the same fields from a model,
    so a caption is either written by hand or generated and then edited; neither
    route is privileged, and the four fields are plain editable text whichever
    wrote them.
    """

    class Meta:
        model = ConversationTurn
        fields = [
            "id",
            "of_conversation",
            "system_prompt",
            "model",
            "query",
            "question",
            "question_note",
            "question_summary",
            "answer",
            "answer_note",
            "answer_summary",
            "created_at",
            "updated_at",
        ]


class ConversationSerializer(
    OptionalQueryMixin, NestedReferencesMixin, serializers.ModelSerializer
):
    """
    A conversation with every turn and reference embedded.

    `turns` is read-only: a turn is added through `conversation/<id>/turns/`,
    which asks a language model for the answer, or edited through its own
    endpoint. Accepting turns nested here would let a client write an answer the
    system did not produce.
    """

    turns = ConversationTurnSerializer(many=True, read_only=True)
    references = ConversationRefSerializer(many=True, required=False)
    references_parent_field = "of_conversation"

    class Meta:
        model = Conversation
        fields = [
            "id",
            "owned_by",
            "title",
            "context_full",
            "context_dense",
            "goal",
            "system_prompt",
            "model",
            "query_latest",
            "conversation_history",
            "metadata",
            "created_at",
            "updated_at",
            "turns",
            "references",
        ]
        extra_kwargs = {
            # Set from the request; see StudyNoteSerializer.
            "owned_by": {"read_only": True},
        }

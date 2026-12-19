"""Questions and answers, and their references."""

from rest_framework import serializers

from study.models import QuestionAnswer, QuestionAnswerRef
from study.serializers.queries import OptionalQueryMixin
from study.serializers.references import (
    LibraryReferenceSerializer,
    NestedReferencesMixin,
)


class QuestionAnswerRefSerializer(LibraryReferenceSerializer):
    parent_field = "of_questionanswer"

    class Meta:
        model = QuestionAnswerRef
        fields = [
            "id",
            "title",
            "is_pinned",
            "order_key",
            "of_questionanswer",
            "in_book",
            "in_book_mn",
            "on_page",
            "in_section",
            "in_section_pf",
            "in_block",
            "in_block_pi",
        ]
        extra_kwargs = {
            "of_questionanswer": {"required": False},
        }


class QuestionAnswerSerializer(
    OptionalQueryMixin, NestedReferencesMixin, serializers.ModelSerializer
):
    references = QuestionAnswerRefSerializer(many=True, required=False)
    references_parent_field = "of_questionanswer"

    class Meta:
        model = QuestionAnswer
        fields = [
            "id",
            "of_studynote",
            "owned_by",
            "is_canned",
            "title",
            "query",
            "question",
            "question_note",
            "answer",
            "answer_note",
            "references",
        ]
        extra_kwargs = {
            # Set from the request; see StudyNoteSerializer.
            "owned_by": {"read_only": True},
        }

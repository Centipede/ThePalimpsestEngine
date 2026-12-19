"""Study notes and their references."""

from rest_framework import serializers

from study.models import StudyNote, StudyNoteRef
from study.serializers.references import (
    LibraryReferenceSerializer,
    NestedReferencesMixin,
)


class StudyNoteRefSerializer(LibraryReferenceSerializer):
    parent_field = "of_studynote"

    class Meta:
        model = StudyNoteRef
        fields = [
            "id",
            "title",
            "is_pinned",
            "order_key",
            "of_studynote",
            "in_book",
            "in_book_mn",
            "on_page",
            "in_section",
            "in_section_pf",
            "in_block",
            "in_block_pi",
        ]
        extra_kwargs = {
            # Known from the URL when nested, and from the note being written
            # when embedded. The frontend sends neither.
            "of_studynote": {"required": False},
        }


class StudyNoteSerializer(NestedReferencesMixin, serializers.ModelSerializer):
    """
    A note with its references embedded.

    Not here, and gone on purpose: `searchhits_simple`. `NoteSearchHitSimple` is
    not migrated -- see study/models/__init__.py -- so the key is absent rather
    than served as an empty list. Nothing in the Vue app reads it.
    """

    references = StudyNoteRefSerializer(many=True, required=False)
    references_parent_field = "of_studynote"

    class Meta:
        model = StudyNote
        fields = ["id", "title", "content_md", "owned_by", "references"]
        extra_kwargs = {
            # The view sets the owner from the request. Writable here, as the
            # old server left it, would let a client hand its own note to
            # somebody else -- a write no screen makes and no one wants. The key
            # is still served, so the payload is unchanged.
            "owned_by": {"read_only": True},
        }

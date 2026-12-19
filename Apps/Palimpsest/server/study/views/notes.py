"""
Study notes and their references.

Both viewsets are scoped to the requesting reader, and that scoping is the only
access control the study side has or needs: there is one household and one
account, but a note is still the reader's and nothing here will serve somebody
else's. The filtering happens in `get_queryset`, so it governs retrieve, update
and destroy as well as list -- a reader cannot reach another's note by guessing
its id.
"""

from rest_framework.viewsets import ModelViewSet

from study.models import StudyNote, StudyNoteRef
from study.serializers import StudyNoteRefSerializer, StudyNoteSerializer


class StudyNoteViewSet(ModelViewSet):
    """
    /study-notes/ and /study-notes/<pk>/

    The two query parameters are how the section reader finds the notes attached
    to the chapter it has open. They filter the note by its references, so
    `distinct()` is required: a note with three references into one section would
    otherwise come back three times.
    """

    serializer_class = StudyNoteSerializer

    def get_queryset(self):
        queryset = StudyNote.objects.filter(
            owned_by=self.request.user
        ).prefetch_related("references")

        # Both at once narrows to notes referencing that section of that book --
        # not notes referencing either, which is why they go into one filter()
        # call rather than two. A single filter() spans one reference row; two
        # chained calls would match a note with a reference to the right book and
        # a separate reference to a section of some other book.
        criteria = {}
        in_book_mn = self.request.query_params.get("in_book_mn")
        in_section_pf = self.request.query_params.get("in_section_pf")
        if in_book_mn:
            criteria["references__in_book_mn"] = in_book_mn
        if in_section_pf:
            criteria["references__in_section_pf"] = in_section_pf

        if criteria:
            queryset = queryset.filter(**criteria).distinct()

        return queryset

    def perform_create(self, serializer):
        serializer.save(owned_by=self.request.user)


class StudyNoteRefViewSet(ModelViewSet):
    """
    /study-notes/<studynote_pk>/references/ and .../<pk>/

    Nested, and spelled out by hand in urls.py rather than produced by
    drf-nested-routers: one nested resource does not earn a dependency.

    The queryset filters on the owner as well as the note, so a reference cannot
    be read or written through somebody else's note id.
    """

    serializer_class = StudyNoteRefSerializer

    def get_queryset(self):
        return StudyNoteRef.objects.filter(
            of_studynote_id=self.kwargs["studynote_pk"],
            of_studynote__owned_by=self.request.user,
        )

    def perform_create(self, serializer):
        # The parent comes from the URL, never from the body.
        serializer.save(of_studynote_id=self.kwargs["studynote_pk"])

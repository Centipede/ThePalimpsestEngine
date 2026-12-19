"""Study notes, with their references edited inline."""

from django.contrib import admin

from study.models import StudyNote, StudyNoteRef


class StudyNoteRefInline(admin.TabularInline):
    """
    A note's references, on the note's own page.

    `raw_id_fields` on all four library pointers, and that is not cosmetic: a
    select widget over LSContent would try to render every content block in the
    library, and the page would never finish loading.
    """

    model = StudyNoteRef
    extra = 0
    raw_id_fields = ["in_book", "on_page", "in_section", "in_block"]
    fields = [
        "order_key",
        "is_pinned",
        "in_book",
        "in_book_mn",
        "in_section",
        "in_section_pf",
        "in_block",
        "in_block_pi",
        "on_page",
    ]


@admin.register(StudyNote)
class StudyNoteAdmin(admin.ModelAdmin):
    list_display = ["id", "title", "owned_by"]
    list_filter = ["owned_by"]
    search_fields = ["title", "content_md"]
    list_select_related = ["owned_by"]
    ordering = ["title", "id"]
    inlines = [StudyNoteRefInline]

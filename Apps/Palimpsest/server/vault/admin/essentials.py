"""
Digests, outlines, and the switch that decides which books get them.
"""

from django.contrib import admin

from vault.models import (
    EssentialApplication,
    EssentialDigest,
    EssentialOutline,
)


@admin.register(EssentialDigest)
class EssentialDigestAdmin(admin.ModelAdmin):
    list_display = [
        "id",
        "in_book_mn",
        "in_section_pf",
        "in_block_pi",
        "caption",
        "absorbed_at",
    ]
    # absorbed_at is the field worth filtering on: it separates a digest that
    # stands for a whole subtree from one that stands for a section alone.
    list_filter = ["in_book_mn", "absorbed_at"]
    search_fields = ["caption", "theme", "in_section_pf"]
    raw_id_fields = ["in_section", "in_block", "owned_by"]


@admin.register(EssentialOutline)
class EssentialOutlineAdmin(admin.ModelAdmin):
    list_display = ["id", "in_book_mn", "in_section_pf", "in_block_pi", "modified_at"]
    list_filter = ["in_book_mn"]
    search_fields = ["in_section_pf"]
    raw_id_fields = ["in_section", "in_block", "owned_by"]


@admin.register(EssentialApplication)
class EssentialApplicationAdmin(admin.ModelAdmin):
    list_display = ["id", "book", "use_section_digest", "use_section_outline"]
    list_select_related = ["book"]
    raw_id_fields = ["book"]
    filter_horizontal = ["with_topics"]

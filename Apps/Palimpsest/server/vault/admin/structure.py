"""
Pages, sections, content blocks, search blocks and the info records.

The info records live here rather than in a file of their own because the
only ones worth opening are a section's or a block's processing manifest,
and you open them from the section you were already looking at.
"""

from django.contrib import admin

from vault.models import (
    ContentInfoRecord,
    LSContent,
    LSFlow,
    LSSection,
    Page,
    SearchBlock,
    SectionInfoRecord,
    TSNamedLayout,
)


@admin.register(Page)
class PageAdmin(admin.ModelAdmin):
    list_display = ["id", "of_book", "path_id", "page_number", "ppageno", "lpageno"]
    list_filter = ["of_book"]
    search_fields = ["path_id", "ppageno"]
    list_select_related = ["of_book"]
    raw_id_fields = ["of_book"]
    ordering = ["of_book", "page_number"]


@admin.register(TSNamedLayout)
class TSNamedLayoutAdmin(admin.ModelAdmin):
    list_display = ["id", "of_book", "name"]
    list_select_related = ["of_book"]
    raw_id_fields = ["of_book"]


@admin.register(LSFlow)
class LSFlowAdmin(admin.ModelAdmin):
    list_display = ["id", "of_book", "name", "root_section"]
    list_select_related = ["of_book"]
    raw_id_fields = ["of_book", "root_section"]


@admin.register(LSSection)
class LSSectionAdmin(admin.ModelAdmin):
    list_display = [
        "id",
        "of_book",
        "path_full",
        "level_type",
        "number_code",
        "pure_title",
        "order_key",
    ]
    list_filter = ["of_book", "level_type"]
    search_fields = ["path_full", "path_id", "pure_title", "number_code"]
    list_select_related = ["of_book"]
    # first/last_real_content point into LSContent, and the two cached FKs are
    # the reason this one matters most.
    raw_id_fields = ["of_book", "first_real_content", "last_real_content"]


@admin.register(LSContent)
class LSContentAdmin(admin.ModelAdmin):
    list_display = ["id", "in_section", "path_id", "content_type", "order_key"]
    list_filter = ["content_type"]
    search_fields = ["path_id"]
    list_select_related = ["in_section"]
    raw_id_fields = ["in_section", "first_real_block", "last_real_block"]
    # content_text and content_json are large and nothing here edits them well.
    exclude = ["search_pg_fts"]


@admin.register(SearchBlock)
class SearchBlockAdmin(admin.ModelAdmin):
    list_display = ["id", "of_section", "order_key", "num_tokens", "language"]
    list_filter = ["language"]
    list_select_related = ["of_section"]
    raw_id_fields = [
        "of_section",
        "of_section_info",
        "of_content_info",
        "first_included",
        "last_included",
    ]
    # A 768-dimension vector rendered into a textarea is not useful to anyone,
    # and the FTS vector even less so.
    exclude = ["search_mpnet_v2", "search_pg_fts"]



@admin.register(SectionInfoRecord)
class SectionInfoRecordAdmin(admin.ModelAdmin):
    list_display = [
        "id",
        "kind",
        "in_book_mn",
        "of_section_pf",
        "valid",
        "scheduled",
        "created_at",
    ]
    list_filter = ["kind", "valid", "scheduled", "source"]
    search_fields = ["in_book_mn", "of_section_pf"]
    raw_id_fields = ["of_section"]
    date_hierarchy = "created_at"


@admin.register(ContentInfoRecord)
class ContentInfoRecordAdmin(admin.ModelAdmin):
    list_display = [
        "id",
        "kind",
        "in_book_mn",
        "in_section_pf",
        "of_content_pi",
        "valid",
        "created_at",
    ]
    list_filter = ["kind", "valid", "source"]
    search_fields = ["in_book_mn", "in_section_pf", "of_content_pi"]
    raw_id_fields = ["of_content"]
    date_hierarchy = "created_at"

"""
Identities, contexts, occurrences and the candidates between them.
"""

from django.contrib import admin

from vault.models import (
    FindingCandidate,
    FindingContext,
    FindingOccurrence,
    FoundIdentity,
)


@admin.register(FoundIdentity)
class FoundIdentityAdmin(admin.ModelAdmin):
    list_display = ["id", "name", "wikidata_qid", "of_facet", "dossier_built_at"]
    list_filter = ["of_facet"]
    search_fields = ["name", "wikidata_qid"]
    list_select_related = ["of_facet"]
    ordering = ["name"]


@admin.register(FindingContext)
class FindingContextAdmin(admin.ModelAdmin):
    list_display = [
        "id",
        "name_probably",
        "of_facet",
        "of_identity",
        "in_book_mn",
        "in_section_pf",
    ]
    list_filter = ["of_facet", "in_book_mn"]
    search_fields = ["name_probably", "in_section_pf"]
    list_select_related = ["of_facet", "of_identity"]
    raw_id_fields = ["in_section", "of_identity", "owned_by"]


@admin.register(FindingOccurrence)
class FindingOccurrenceAdmin(admin.ModelAdmin):
    list_display = [
        "id",
        "name",
        "scope",
        "of_facet",
        "in_book_mn",
        "in_section_pf",
        "in_block_pi",
    ]
    list_filter = ["scope", "of_facet", "in_book_mn"]
    search_fields = ["name", "quote", "in_section_pf"]
    list_select_related = ["of_facet"]
    raw_id_fields = [
        "of_context",
        "in_book",
        "in_section",
        "in_block",
        "on_page",
        "owned_by",
    ]


@admin.register(FindingCandidate)
class FindingCandidateAdmin(admin.ModelAdmin):
    list_display = [
        "id",
        "of_identity",
        "of_context",
        "stage",
        "verdict",
        "triage_probability",
        "probability",
        "decided_at",
    ]
    list_filter = ["verdict", "stage", "of_facet", "in_book_mn"]
    search_fields = ["in_section_pf", "reasoning"]
    list_select_related = ["of_identity", "of_context", "of_facet"]
    raw_id_fields = ["of_identity", "of_context", "suggested_by", "decided_by"]

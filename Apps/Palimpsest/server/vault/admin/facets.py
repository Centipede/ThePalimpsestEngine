"""
Facet queries and their applications to books and topics.
"""

from django.contrib import admin

from vault.models import (
    FacetApplication,
    FacetQuery,
)


@admin.register(FacetQuery)
class FacetQueryAdmin(admin.ModelAdmin):
    list_display = [
        "id",
        "machine_name_singular",
        "machine_name_plural",
        "name",
        "symbol",
        "query_data",
        "order_key",
    ]
    search_fields = ["machine_name_singular", "machine_name_plural", "name"]
    ordering = ["order_key", "machine_name_singular"]


@admin.register(FacetApplication)
class FacetApplicationAdmin(admin.ModelAdmin):
    list_display = [
        "id",
        "facet",
        "book",
        "topic",
        "disable",
        "use_section_one",
        "use_section_few",
        "use_section_many",
        "use_content_all",
    ]
    list_filter = ["disable", "facet"]
    list_select_related = ["facet", "book", "topic"]
    raw_id_fields = ["book", "topic"]

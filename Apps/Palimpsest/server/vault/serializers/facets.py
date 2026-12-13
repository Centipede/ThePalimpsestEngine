"""
Facets: what the corpus is asked for, and where each question is switched on.

A `FacetQuery` is the question. A `FacetApplication` is one place it applies --
to a book, or to a topic, from which it cascades down to every book under that
topic. Both field lists are the frontend's own `FacetQuery` and
`FacetApplication` interfaces, read off `types/library.ts`, which is why the
prompt and schema blobs are here: the staff facet editor edits them.
"""

from rest_framework import serializers

from vault.models import FacetApplication, FacetQuery


class FacetApplicationSerializer(serializers.ModelSerializer):
    class Meta:
        model = FacetApplication
        fields = [
            "id",
            "disable",
            "facet",
            "book",
            "topic",
            "use_section_one",
            "use_section_few",
            "use_section_many",
            "use_segment_one",
            "use_segment_few",
            "use_segment_many",
            "use_content_all",
            "render_method",
        ]


class FacetQueryBriefSerializer(serializers.ModelSerializer):
    """
    The facet as a column header: enough to group, label and order by, and none
    of the per-language prompt blobs the full serializer carries.
    """

    class Meta:
        model = FacetQuery
        fields = [
            "id",
            "name",
            "machine_name_singular",
            "machine_name_plural",
            "symbol",
            "order_key",
        ]


class FacetQuerySerializer(serializers.ModelSerializer):
    """
    The whole facet, prompts and schemas included, for the staff editor.

    `order_key` is in the list and the old `__all__` shipped it too; it is what
    the chips are ordered by, so leaving it out would scramble them.
    """

    facet_applications = FacetApplicationSerializer(
        many=True, read_only=True, source="facetapplications"
    )

    class Meta:
        model = FacetQuery
        fields = [
            "id",
            "name",
            "order_key",
            "machine_name_singular",
            "machine_name_plural",
            "symbol",
            "prose_description",
            "query_block",
            "query_section_one",
            "query_section_few",
            "query_section_many",
            "query_data",
            "schema_scratchpad",
            "schema_section_one",
            "schema_section_few",
            "schema_section_many",
            "facet_applications",
        ]

    def to_representation(self, instance):
        data = super().to_representation(instance)
        # ?stats=1 only: two counting queries per facet, which the list view must
        # not pay. The editor's detail view asks for one facet at a time.
        if self.context.get("stats"):
            data["occurrences_count"] = instance.findingoccurrences.count()
            data["contexts_count"] = instance.findingcontexts.count()
        return data

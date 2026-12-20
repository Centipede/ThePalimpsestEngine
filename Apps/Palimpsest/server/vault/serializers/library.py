"""
Authors, topics and books.

Explicit `fields` lists throughout, never `fields = "__all__"`. The old server
used __all__, which is exactly how its book payload grew to 23 fields and how
"we dropped a model" turned into a frontend-visible event. An explicit list is a
contract you can read and diff.
"""

from rest_framework import serializers

from vault.studyrefs import study_references
from vault.models import (
    Author,
    Book,
    FacetQuery,
    Topic,
    cascade_facets_for_book_bulk,
    load_topic_facet_applications,
)
from vault.serializers.facets import FacetApplicationSerializer
from vault.tools.paths import format_numbers_as_ranges


class AuthorSerializer(serializers.ModelSerializer):
    class Meta:
        model = Author
        fields = ["id", "full_name", "abbrev"]


class TopicSerializer(serializers.ModelSerializer):
    # PathField subclasses TextField so ModelSerializer would map it to CharField
    # anyway; declared explicitly because the string form is load-bearing for the
    # frontend, which types Topic.path as a string. PathValue stringifies dotted.
    path = serializers.CharField()
    facet_applications = FacetApplicationSerializer(
        many=True, read_only=True, source="facetapplications"
    )

    class Meta:
        model = Topic
        fields = [
            "id",
            "path",
            "library_code",
            "name",
            "prose_description",
            "facet_applications",
        ]

    def to_representation(self, instance):
        data = super().to_representation(instance)

        # ?tree=1 adds the nested form the library store expects. The children
        # index is built once per request by TopicViewSet and passed in through
        # the context, so this recursion costs no queries.
        if self.context.get("tree"):
            index = self.context.get("topic_children", {})
            data["parent"] = self.context.get("topic_parents", {}).get(instance.pk)
            data["children"] = TopicSerializer(
                index.get(str(instance.path), []), many=True, context=self.context
            ).data

        return data


class TopicUpdateSerializer(serializers.ModelSerializer):
    """
    What the topic editor may change.

    Separate from the read serializer because `path` is not editable through the
    API: moving a topic moves its whole subtree, which is an ltree operation, not
    a field write.
    """

    class Meta:
        model = Topic
        fields = ["library_code", "name", "prose_description"]


class BookSerializer(serializers.ModelSerializer):
    page_ranges = serializers.SerializerMethodField()
    facet_applications = FacetApplicationSerializer(
        many=True, read_only=True, source="facetapplications"
    )
    facet_applications_cascaded = serializers.SerializerMethodField()
    question_answers = serializers.SerializerMethodField()
    conversations = serializers.SerializerMethodField()
    studynotes = serializers.SerializerMethodField()

    class Meta:
        model = Book
        fields = [
            "id",
            "title",
            "abbrev",
            "language",
            "published",
            "machine_name",
            "thumbnail_url",
            "thumbnail_local",
            "authors",
            "organizations",
            "physical_properties",
            "by_author",
            "by_authors",
            "topics",
            "page_ranges",
            "facet_applications",
            "facet_applications_cascaded",
            "question_answers",
            "conversations",
            "studynotes",
        ]

    def get_page_ranges(self, obj):
        # The view can hand the page numbers over pre-aggregated -- one query for
        # the whole list instead of a scan per book -- and falls back to the
        # model's own query when it has not.
        numbers = getattr(obj, "agg_page_numbers", None)
        if numbers is None:
            return obj.page_ranges()
        return format_numbers_as_ranges([n for n in numbers if n is not None])

    def _cascade_inputs(self):
        """
        The facet list and the topic-level applications are the same for every
        book in a response, so they are loaded once and kept on the shared
        serializer context: two queries per request rather than per book.
        """
        context = self.context

        facets = context.get("_all_facets")
        if facets is None:
            facets = list(FacetQuery.objects.all())
            context["_all_facets"] = facets

        topic_applications = context.get("_topic_facet_applications")
        if topic_applications is None:
            topic_applications = load_topic_facet_applications()
            context["_topic_facet_applications"] = topic_applications

        return facets, topic_applications

    def get_facet_applications_cascaded(self, obj):
        """
        Every facet in force for this book: its own applications, plus the ones
        inherited from the topics it sits under.

        This replaces the constant [] that stood here while facets were not
        migrated -- the shim that vault/compat.py no longer carries.
        """
        facets, topic_applications = self._cascade_inputs()
        active = cascade_facets_for_book_bulk(obj, facets, topic_applications)
        return FacetApplicationSerializer(active, many=True).data

    # The reader's own material attached to this book as a whole. Null when not
    # asked for; see vault/studyrefs.py.
    def get_question_answers(self, obj):
        return study_references(obj, self.context, "qas")

    def get_conversations(self, obj):
        return study_references(obj, self.context, "conversations")

    def get_studynotes(self, obj):
        return study_references(obj, self.context, "studynotes")

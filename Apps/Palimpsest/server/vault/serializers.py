"""
Library serializers.

Explicit `fields` lists throughout, never `fields = "__all__"`. The old server
used __all__, which is exactly how its book payload grew to 23 fields and how
"we dropped a model" turned into a frontend-visible event. An explicit list is a
contract you can read and diff.
"""

from rest_framework import serializers

from vault.compat import ConstantListField
from vault.models import Author, Book, Topic


class AuthorSerializer(serializers.ModelSerializer):
    class Meta:
        model = Author
        fields = ["id", "full_name", "abbrev"]


class TopicSerializer(serializers.ModelSerializer):
    # PathField subclasses TextField so ModelSerializer would map it to CharField
    # anyway; declared explicitly because the string form is load-bearing for the
    # frontend, which types Topic.path as a string. PathValue stringifies dotted.
    path = serializers.CharField()

    class Meta:
        model = Topic
        fields = ["id", "path", "library_code", "name", "prose_description"]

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


class BookSerializer(serializers.ModelSerializer):
    # A constant []; see vault/compat.py for why it is emitted at all.
    facet_applications_cascaded = ConstantListField()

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
            "facet_applications_cascaded",
        ]

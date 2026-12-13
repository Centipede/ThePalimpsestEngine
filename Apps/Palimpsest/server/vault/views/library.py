"""
Authors, topics and books.

The payload contract these reproduce is the old server's, because the Vue app is
in production use and was not changed to accommodate this backend. Two details
carry most of the weight:

  * the book list is an unpaginated bare array in a specific order, and
  * books are addressed by machine_name, never by pk.
"""

from django.contrib.postgres.aggregates import ArrayAgg
from django.shortcuts import get_object_or_404
from rest_framework.response import Response
from rest_framework.viewsets import ModelViewSet

from vault.models import Author, Book, Topic
from vault.serializers import (
    AuthorSerializer,
    BookSerializer,
    TopicSerializer,
    TopicUpdateSerializer,
)
from vault.tools import trees


class AuthorViewSet(ModelViewSet):
    queryset = Author.objects.all().order_by("full_name", "abbrev")
    serializer_class = AuthorSerializer


class TopicViewSet(ModelViewSet):
    queryset = Topic.objects.all().prefetch_related("facetapplications")
    serializer_class = TopicSerializer

    def get_serializer_class(self):
        if self.action in ("update", "partial_update"):
            return TopicUpdateSerializer
        return TopicSerializer

    def get_serializer_context(self):
        context = super().get_serializer_context()
        context["tree"] = self.request.query_params.get("tree") == "1"
        return context

    def perform_create(self, serializer):
        # The parent is where in the tree the topic goes, not a field on it:
        # django_ltree derives the child's path from the parent's.
        parent_id = self.request.data.get("parent")
        if parent_id:
            serializer.save(parent=get_object_or_404(Topic, pk=parent_id))
        else:
            serializer.save()

    def destroy(self, request, *args, **kwargs):
        # 405, as the old server did. Deleting a topic orphans the subtree below
        # it and the books filed under it; there is no safe single-row delete,
        # and no screen asks for one.
        return Response(status=405)

    def list(self, request, *args, **kwargs):
        topics = list(self.filter_queryset(self.get_queryset()))

        if request.query_params.get("tree") != "1":
            return Response(self.get_serializer(topics, many=True).data)

        # One query for the whole forest, stitched together in Python, and only
        # the roots are returned -- the library store recurses into `children`
        # itself, so handing it every node would duplicate the topic list.
        context = self.get_serializer_context()
        context["topic_children"] = trees.index_by_parent(topics)
        context["topic_parents"] = self._parent_ids(topics)

        serializer = self.get_serializer(
            trees.roots_only(topics), many=True, context=context
        )
        return Response(serializer.data)

    @staticmethod
    def _parent_ids(topics):
        """Topic pk -> parent pk, derived from the ltree paths, no extra queries."""
        by_path = {str(topic.path): topic.pk for topic in topics}
        return {
            topic.pk: by_path.get(trees.parent_path(topic))
            for topic in topics
            if trees.parent_path(topic) is not None
        }


class BookViewSet(ModelViewSet):
    serializer_class = BookSerializer

    # stores/library.ts calls /book/<machine_name>/ for both GET and PATCH.
    # Default router config would route on pk and 404 every detail view.
    lookup_field = "machine_name"
    lookup_url_kwarg = "bookmn"
    lookup_value_regex = r"[-\w]+"

    def get_queryset(self):
        # The ordering the frontend's book list arrives in. It lives here rather
        # than on Book.Meta so that it costs a join only on this query -- see
        # vault/models/library.py.
        queryset = (
            Book.objects.select_related("by_author")
            .prefetch_related("topics", "by_authors", "facetapplications")
            .order_by("by_author__abbrev", "published", "abbrev")
        )

        if self.action == "list":
            # One query for every book's page numbers, instead of a scan per
            # book inside the serializer. Study Home renders the whole library.
            queryset = queryset.annotate(
                agg_page_numbers=ArrayAgg("pages__page_number", distinct=True)
            )

        return queryset

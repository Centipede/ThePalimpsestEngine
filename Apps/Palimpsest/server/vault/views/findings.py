"""
Curating findings: the groups, and the mentions inside them.

Every action here delegates to `vault.tools.curation`, which returns
`(result, None)` or `(None, "why not")`. The views' whole job is to turn the
second into a 400 with that sentence in it -- the messages are written to be read
by the person who pressed the button, so they are passed through unchanged.

Staff-gated: creating a group and every curation action. Reading and updating an
occurrence's text are not, which matches the old server -- the chip counts a
reader sees come from the same rows.
"""

import logging

from rest_framework import mixins
from rest_framework.decorators import action
from rest_framework.permissions import IsAdminUser
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework.viewsets import ModelViewSet, ReadOnlyModelViewSet

from vault.models import FindingContext, FindingOccurrence, FoundIdentity
from vault.serializers import (
    FindingContextFatSerializer,
    FindingContextSerializer,
    FindingContextWriteSerializer,
    FindingOccurrenceSerializer,
)
from vault.tools import wikidata
from vault.tools.curation import (
    add_occurrences_to_context,
    cluster_occurrences_to_new_context,
    create_manual_occurrence,
    merge_finding_contexts,
    move_occurrences_to_existing_context,
    move_occurrences_to_new_context,
    remove_occurrences,
)

logger = logging.getLogger(__name__)


class FindingContextViewSet(ModelViewSet):
    queryset = (
        FindingContext.objects.select_related("of_identity", "of_facet")
        .order_by("name_probably", "id")
    )
    serializer_class = FindingContextSerializer

    def get_serializer_class(self):
        # The read serializers cannot create: their of_facet is a read-only
        # machine-name string.
        if self.action == "create":
            return FindingContextWriteSerializer
        return super().get_serializer_class()

    def get_serializer_context(self):
        context = super().get_serializer_context()
        if self.request.query_params.get("include_dossier") == "1":
            context["include_dossier"] = True
        return context

    def get_permissions(self):
        # Creating a context is curation, like the actions below. The read and
        # update verbs keep the project default.
        if self.action == "create":
            return [IsAdminUser()]
        return super().get_permissions()

    def _fat(self, finding_context):
        if finding_context is None:
            return None
        return FindingContextFatSerializer(
            finding_context, context=self.get_serializer_context()
        ).data

    @action(detail=True, methods=["post"], permission_classes=[IsAdminUser])
    def merge(self, request, pk=None):
        """
        POST {"source_context_ids": [12, 19], "name_probably": "Ada Lovelace"}

        Folds the named groups into one and deletes the ones left empty. An
        identified group always survives, whichever pk the request was addressed
        to; two groups carrying different found identities refuse to merge.
        """
        result, error = merge_finding_contexts(
            self.get_object(),
            request.data.get("source_context_ids"),
            name=request.data.get("name_probably"),
            user=request.user,
        )
        if error:
            return Response({"error": error}, status=400)

        return Response(
            {
                "status": "success",
                "target_context": self._fat(result["target_context"]),
                "deleted_context_ids": result["deleted_context_ids"],
                "moved_occurrence_ids": result["moved_occurrence_ids"],
            }
        )

    @action(detail=True, methods=["post"], permission_classes=[IsAdminUser])
    def move_occurrences_to_new_context(self, request, pk=None):
        """
        POST {"occurrence_ids": [301, 305], "name_probably": "The younger Ada"}

        The split tool: moves the checked mentions out of this group into a
        brand new, unidentified one. Refused for a group that carries a found
        identity. If every mention moves, this group is deleted and
        source_deleted says so.
        """
        result, error = move_occurrences_to_new_context(
            self.get_object(),
            request.data.get("occurrence_ids"),
            name=request.data.get("name_probably"),
            user=request.user,
        )
        if error:
            return Response({"error": error}, status=400)

        return Response(
            {
                "status": "success",
                "new_context": self._fat(result["new_context"]),
                "source_context": self._fat(result["source_context"]),
                "source_deleted": result["source_deleted"],
                "moved_occurrence_ids": result["moved_occurrence_ids"],
            }
        )

    @action(detail=True, methods=["post"], permission_classes=[IsAdminUser])
    def move_occurrences_to_existing_context(self, request, pk=None):
        """
        POST {"occurrence_ids": [301], "target_context_id": 12}

        Moves the checked mentions into an existing group of the same facet and
        section. This group is deleted if nothing is left in it.
        """
        result, error = move_occurrences_to_existing_context(
            self.get_object(),
            request.data.get("occurrence_ids"),
            request.data.get("target_context_id"),
            user=request.user,
        )
        if error:
            return Response({"error": error}, status=400)

        return Response(
            {
                "status": "success",
                "target_context": self._fat(result["target_context"]),
                "source_context": self._fat(result["source_context"]),
                "source_deleted": result["source_deleted"],
                "moved_occurrence_ids": result["moved_occurrence_ids"],
            }
        )

    @action(detail=True, methods=["post"], permission_classes=[IsAdminUser])
    def add_occurrences(self, request, pk=None):
        """POST {"occurrence_ids": [412, 413]}"""
        result, error = add_occurrences_to_context(
            self.get_object(),
            request.data.get("occurrence_ids"),
            user=request.user,
        )
        if error:
            return Response({"error": error}, status=400)

        return Response(
            {
                "status": "success",
                "target_context": self._fat(result["target_context"]),
                "moved_occurrence_ids": result["moved_occurrence_ids"],
                "deleted_context_ids": result["deleted_context_ids"],
            }
        )

    @action(detail=True, methods=["post"])
    def link_identity(self, request, pk=None):
        """
        POST {"wikidata_id": "Q7259"} -> this group is that person.

        The identity is created on first use and its name and Wikipedia link are
        fetched from Wikidata. **Both fetches are allowed to fail**: a Wikidata
        outage must not cost the reader the link they just made, so the QID
        stands in for a name that could not be fetched and the link is simply
        absent -- `retry_wikipedia_link` is the second chance.

        The old server also seeded the background identity scan from here, on
        the reasoning that linking by hand is the best signal of where the
        reader is. That is not migrated: nothing in this backend runs a scan, so
        seeding one would write a task row for work that will never start.
        """
        qid = request.data.get("wikidata_id")
        if not qid:
            return Response({"error": "wikidata_id is required"}, status=400)

        finding_context = self.get_object()
        identity, created = FoundIdentity.objects.get_or_create(wikidata_qid=qid)

        if created or not identity.name:
            identity.name = wikidata.english_label(qid) or identity.name or qid

            link = wikidata.wikipedia_link(qid)
            if link:
                identity.wikipedia_url = link["url"]

            # A new identity inherits the group's facet: a person linked from a
            # people group is a person.
            if finding_context.of_facet:
                identity.of_facet = finding_context.of_facet

            identity.save()

        finding_context.of_identity = identity
        finding_context.save(update_fields=["of_identity", "modified_at"])

        return Response(self._fat(finding_context))

    @action(detail=True, methods=["post"])
    def unlink_identity(self, request, pk=None):
        """POST -> this group is nobody in particular again."""
        finding_context = self.get_object()
        finding_context.of_identity = None
        finding_context.save(update_fields=["of_identity", "modified_at"])
        return Response(self._fat(finding_context))

    @action(detail=True, methods=["post"])
    def retry_wikipedia_link(self, request, pk=None):
        """
        POST -> fetch the Wikipedia article again for the linked identity.

        The second chance for the fetch that link_identity is allowed to lose.
        """
        identity = self.get_object().of_identity
        if not identity or not identity.wikidata_qid:
            return Response(
                {"error": "No linked identity with a Wikidata ID found"}, status=400
            )

        link = wikidata.wikipedia_link(identity.wikidata_qid)
        if link:
            identity.wikipedia_url = link["url"]
            identity.save(update_fields=["wikipedia_url"])
        else:
            return Response(
                {
                    "error": (
                        "Wikidata has no English Wikipedia article for "
                        f"{identity.wikidata_qid}, or the lookup is unavailable."
                    )
                },
                status=400,
            )

        return Response(self._fat(self.get_object()))


class FindingOccurrenceViewSet(mixins.UpdateModelMixin, ReadOnlyModelViewSet):
    """
    Read plus the curation actions.

    Read-only rather than a full ModelViewSet because the serializer is
    read-shaped: it exposes `in_block_pi` but not the `in_block` FK, so a POST
    through it produced a row with no block pointer and a `scope` left at the
    column default. Creating a finding by hand goes through `create_manual`,
    which resolves the block properly.
    """

    queryset = FindingOccurrence.objects.select_related(
        "of_facet", "of_context"
    ).order_by("id")
    serializer_class = FindingOccurrenceSerializer

    def get_permissions(self):
        if self.action in ("update", "partial_update"):
            return [IsAdminUser()]
        return super().get_permissions()

    @action(detail=False, methods=["post"], permission_classes=[IsAdminUser])
    def cluster_to_new_context(self, request):
        """POST {"occurrence_ids": [412, 413], "name_probably": "Ada Lovelace"}"""
        result, error = cluster_occurrences_to_new_context(
            request.data.get("occurrence_ids"),
            name=request.data.get("name_probably"),
            user=request.user,
        )
        if error:
            return Response({"error": error}, status=400)

        context = self.get_serializer_context()
        return Response(
            {
                "status": "success",
                "new_context": FindingContextFatSerializer(
                    result["new_context"], context=context
                ).data,
                "moved_occurrence_ids": result["moved_occurrence_ids"],
                "deleted_context_ids": result["deleted_context_ids"],
            }
        )

    @action(detail=False, methods=["post"], permission_classes=[IsAdminUser])
    def remove(self, request):
        """
        POST {"occurrence_ids": [412, 413], "delete_from_block": false}

        `delete_from_block=false` detaches: the rows survive with no group and
        stay visible in the block payload, which is where an unclustered finding
        normally lives. `true` deletes them outright. Either way, groups left
        holding nothing are removed.
        """
        result, error = remove_occurrences(
            request.data.get("occurrence_ids"),
            delete_from_block=bool(request.data.get("delete_from_block", False)),
            user=request.user,
        )
        if error:
            return Response({"error": error}, status=400)

        context = self.get_serializer_context()
        return Response(
            {
                "status": "success",
                "detached_occurrence_ids": result["detached_occurrence_ids"],
                "deleted_occurrence_ids": result["deleted_occurrence_ids"],
                "deleted_context_ids": result["deleted_context_ids"],
                "affected_contexts": FindingContextFatSerializer(
                    result["affected_contexts"], many=True, context=context
                ).data,
            }
        )

    @action(detail=False, methods=["post"], permission_classes=[IsAdminUser])
    def create_manual(self, request):
        """
        POST {"block_id": 9912,  # or the book_mn/section_pf/block_pi triple
              "facet": "person",  # or "facet_id": 3
              "quote": "the exact words", "name": "Ada", "description": "...",
              "context_id": 12}   # or "new_context": {"name_probably": "Ada"}

        Records a finding the gather run missed. The quote is located with the
        same fuzzy matcher the pipeline uses so the frontend can highlight it,
        but a quote that cannot be found is still accepted -- `quote_located`
        reports which happened.
        """
        return _create_manual(
            request,
            self.get_serializer_context(),
            block_id=request.data.get("block_id"),
            book_mn=request.data.get("book_mn"),
            section_pf=request.data.get("section_pf"),
            block_pi=request.data.get("block_pi"),
            facet=request.data.get("facet"),
            context_id=request.data.get("context_id"),
        )


class FindingOccurrenceNestedCreateView(APIView):
    """
    POST /book/<mn>/section/<pf>/content/<pi>/finding-occurrence/

    The same creation, addressed by where the finding is rather than by ids. The
    reader's own "I found one here" button posts this, from a paragraph it
    already knows the path of.

    The body keys differ from `create_manual`'s: `of_facet` and `of_context`,
    which are what the occurrence serializer calls them, because the frontend
    builds this body from the object it is looking at.
    """

    permission_classes = [IsAdminUser]

    def post(self, request, bookmn, secpf, blockpi):
        return _create_manual(
            request,
            {"request": request},
            book_mn=bookmn,
            section_pf=secpf,
            block_pi=blockpi,
            facet=request.data.get("of_facet"),
            context_id=request.data.get("of_context"),
        )


def _create_manual(request, serializer_context, **located):
    """The body both creation routes share, once."""
    result, error = create_manual_occurrence(
        facet_id=request.data.get("facet_id"),
        quote=request.data.get("quote"),
        name=request.data.get("name"),
        description=request.data.get("description"),
        new_context=request.data.get("new_context"),
        user=request.user,
        **located,
    )
    if error:
        return Response({"error": error}, status=400)

    target = result["target_context"]
    return Response(
        {
            "status": "success",
            "occurrence": FindingOccurrenceSerializer(
                result["occurrence"], context=serializer_context
            ).data,
            "quote_located": result["quote_located"],
            "target_context": (
                FindingContextFatSerializer(target, context=serializer_context).data
                if target
                else None
            ),
            "context_created": result["context_created"],
        },
        status=201,
    )

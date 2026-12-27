"""
The identities a reader has confirmed, and the first column of the staff work
area.

    GET /found-identity/?of_facet=people&book_mn=belu-soconreal&q=leop&order=pending&limit=25

The list is a different payload from the detail: rows carry the chip counts and
the facet header, the detail carries the two dense briefings a curator reads when
a row is expanded. Nearly every query expression in here exists to keep one
multi-valued join from inflating another -- the comments say which.
"""

from django.db.models import (
    BooleanField,
    Count,
    Exists,
    ExpressionWrapper,
    F,
    IntegerField,
    OuterRef,
    Q,
    Subquery,
)
from django.db.models.functions import Coalesce
from django.shortcuts import get_object_or_404
from rest_framework.decorators import action
from rest_framework.permissions import IsAdminUser
from rest_framework.response import Response
from rest_framework.viewsets import ModelViewSet

from vault.models import FindingCandidate, FindingContext, FoundIdentity, LSSection
from vault.pagination import OptInLimitOffsetPagination
from vault.serializers import (
    FoundIdentityRowSerializer,
    FoundIdentitySerializer,
    InSectionSerializer,
)
from vault.tools.decisions import found_in_tree_for_identity, match_status_for_identity
from vault.tools.scanning import request_dossier_rebuild, start_identity_scan
from vault.views.filters import filter_queryset_by_facet


class FoundIdentityViewSet(ModelViewSet):
    queryset = FoundIdentity.objects.all().order_by("name")
    serializer_class = FoundIdentitySerializer
    pagination_class = OptInLimitOffsetPagination

    # Column 1 uses facets as section headers, so facet order is the default.
    # 'pending' puts the fullest review queue on top; 'recent' the identities
    # most recently worked on.
    ORDERINGS = {
        "facet": [
            "of_facet__order_key",
            "of_facet__machine_name_plural",
            "name",
            "id",
        ],
        "name": ["name", "id"],
        "pending": ["-pending_compared", "-pending_triage", "name", "id"],
        "recent": [F("dossier_built_at").desc(nulls_last=True), "name", "id"],
    }

    def get_serializer_class(self):
        if self.action == "list":
            return FoundIdentityRowSerializer
        return super().get_serializer_class()

    def get_serializer_context(self):
        context = super().get_serializer_context()
        if self.request.query_params.get("include_dossier") == "1":
            context["include_dossier"] = True
        return context

    def get_queryset(self):
        queryset = super().get_queryset()

        if self.request.query_params.get("include_dossier") != "1":
            # The briefings run to several KB each. Without this they cross the
            # wire from Postgres even when the serializer is going to drop them.
            queryset = queryset.defer("llm_wikipedia", "llm_corpus")

        if self.action != "list":
            return queryset

        pending = FindingCandidate.Verdict.PENDING
        contexts_of = FindingContext.objects.filter(of_identity=OuterRef("pk"))

        queryset = queryset.select_related("of_facet").annotate(
            # Both counts hang off the same reverse relation, so Django emits
            # one LEFT JOIN with two FILTER clauses: they cannot inflate each
            # other.
            pending_compared=Count(
                "findingcandidates",
                distinct=True,
                filter=Q(
                    findingcandidates__verdict=pending,
                    findingcandidates__stage=FindingCandidate.Stage.COMPARED,
                ),
            ),
            pending_triage=Count(
                "findingcandidates",
                distinct=True,
                filter=Q(
                    findingcandidates__verdict=pending,
                    findingcandidates__stage=FindingCandidate.Stage.TRIAGE,
                ),
            ),
            # A second multi-valued join would make the row set the cross
            # product of candidates x contexts, so these two are correlated
            # subqueries. Each is grouped on of_identity, the correlated key,
            # which is what makes it exactly one row; .order_by() keeps
            # Meta.ordering out of the GROUP BY.
            context_count=Coalesce(
                Subquery(
                    contexts_of.order_by()
                    .values("of_identity")
                    .annotate(n=Count("pk"))
                    .values("n")[:1],
                    output_field=IntegerField(),
                ),
                0,
            ),
            book_count=Coalesce(
                Subquery(
                    contexts_of.order_by()
                    .values("of_identity")
                    .annotate(n=Count("in_book_mn", distinct=True))
                    .values("n")[:1],
                    output_field=IntegerField(),
                ),
                0,
            ),
            # Computed in SQL, not in Python: reading the deferred fields to
            # test them would re-fetch both briefings one row at a time.
            has_dossier=ExpressionWrapper(
                Q(llm_wikipedia__isnull=False, llm_wikipedia__gt="")
                | Q(llm_corpus__isnull=False, llm_corpus__gt=""),
                output_field=BooleanField(),
            ),
        )

        params = self.request.query_params
        queryset = filter_queryset_by_facet(queryset, params.get("of_facet"))
        queryset = self._filter_by_book(queryset, params.get("book_mn"))
        queryset = self._filter_by_name(queryset, params.get("q"))

        if params.get("has_candidates") == "1":
            queryset = queryset.filter(
                Q(pending_compared__gt=0) | Q(pending_triage__gt=0)
            )

        ordering = self.ORDERINGS.get(params.get("order"), self.ORDERINGS["facet"])
        return queryset.order_by(*ordering)

    @staticmethod
    def _filter_by_book(queryset, book_mn):
        """
        `?book_mn=belu-soconreal` -- already found in that book, or proposed there.

        Exists(), not a join. `.filter(findingcandidates__in_book_mn=...)` would
        reuse the very join the chip counts aggregate over and quietly turn them
        into per-book counts, which is a wrong number rather than a missing one.
        """
        if not book_mn:
            return queryset
        return queryset.annotate(
            _found_here=Exists(
                FindingContext.objects.filter(
                    of_identity=OuterRef("pk"), in_book_mn=book_mn
                )
            ),
            _proposed_here=Exists(
                FindingCandidate.objects.filter(
                    of_identity=OuterRef("pk"),
                    in_book_mn=book_mn,
                    verdict=FindingCandidate.Verdict.PENDING,
                )
            ),
        ).filter(Q(_found_here=True) | Q(_proposed_here=True))

    @staticmethod
    def _filter_by_name(queryset, q):
        """
        `?q=leopold` -- broadly inclusive, as the filter box is meant to be: the
        identity's own name, its QID, the name of a group already linked to it,
        or the name of a group some pending candidate proposes for it.

        Pending only on that last one: a search should not surface an identity
        through a proposal a curator has already turned down. Exists() again, so
        an identity matching through three different contexts is still one row --
        no .distinct() next to the aggregates.

        Deliberately not searching FindingOccurrence.name: it is the largest
        table in the feature, and name_probably is derived from those names
        anyway.
        """
        q = (q or "").strip()
        if not q:
            return queryset
        return queryset.annotate(
            _ctx_hit=Exists(
                FindingContext.objects.filter(
                    of_identity=OuterRef("pk"), name_probably__icontains=q
                )
            ),
            _cand_hit=Exists(
                FindingCandidate.objects.filter(
                    of_identity=OuterRef("pk"),
                    verdict=FindingCandidate.Verdict.PENDING,
                    of_context__name_probably__icontains=q,
                )
            ),
        ).filter(
            Q(name__icontains=q)
            | Q(wikidata_qid__iexact=q)
            | Q(_ctx_hit=True)
            | Q(_cand_hit=True)
        )

    @action(detail=True, methods=["get"])
    def match_status(self, request, pk=None):
        """
        GET -> what the background scan has done for this identity.

        Phase, how far out from the seed chapter it reached, how many sections
        are done, and the candidate counts by verdict -- enough for a "scanning
        chapter 9 of 14" line. Read-only, so it answers truthfully here even
        though nothing in this backend advances a scan.
        """
        result, error = match_status_for_identity(self.get_object())
        if error:
            return Response({"error": error}, status=400)
        return Response(result)

    @action(detail=True, methods=["get"])
    def found_in(self, request, pk=None):
        """
        GET -> the books and chapters this identity is already linked to.

        books -> sections -> the grouped findings in each -> their quotes. This
        is what a curator compares a proposal against, so it is readable by any
        authenticated user, like the section payload it mirrors.
        """
        return Response(found_in_tree_for_identity(self.get_object()))

    @action(detail=True, methods=["post"], permission_classes=[IsAdminUser])
    def start_scan(self, request, pk=None):
        """
        POST {"seed_section_id": 412, "force": false} -- both optional.

        Wakes the background hunt for the other chapters: creates or re-seeds the
        one match-identity task for this identity and leaves it for the runner.
        Nothing is scanned in the request, and no model is called here.

        Without a seed, the identity's most recently touched linked chapter is
        used. `link_identity` knows where the user was reading; a curator
        pressing a button in the work area does not.
        """
        identity = self.get_object()
        seed_section = None
        if request.data.get("seed_section_id"):
            seed_section = get_object_or_404(
                LSSection, pk=request.data["seed_section_id"]
            )

        result, error = start_identity_scan(
            identity,
            seed_section=seed_section,
            force=bool(request.data.get("force")),
        )
        if error:
            return Response({"error": error}, status=400)

        status_result, _ = match_status_for_identity(identity)
        return Response(
            {
                "status": "success",
                "task_id": result["task"].pk,
                "phase": result["phase"],
                "seed_section": InSectionSerializer(result["seed_section"]).data,
                "match_status": status_result,
            }
        )

    @action(detail=True, methods=["post"], permission_classes=[IsAdminUser])
    def rebuild_dossier(self, request, pk=None):
        """
        POST -> queues the rebuild for the runner and returns at once.

        The dossier is two summarizations over up to 40k characters of article
        text, so it belongs on the runner, not in a request. This sets the task's
        phase, which also un-dormants it.

        The old server took {"inline": true} and did the work in the request. It
        is refused here with 501 rather than silently ignored: there is no model
        client in this backend to run it with, and a staff user who asked for the
        blocking path deserves to be told it is gone rather than to watch a
        queued answer and wonder why nothing happened.
        """
        if request.data.get("inline"):
            return Response(
                {
                    "error": (
                        "inline=true built the dossier in the request on the old "
                        "server. This backend has no model client, so there is "
                        "nothing to build it with; the runner is what does this "
                        "now. Post without inline to queue it."
                    )
                },
                status=501,
            )

        identity = self.get_object()
        result, error = request_dossier_rebuild(identity)
        if error:
            return Response({"error": error}, status=400)

        status_result, _ = match_status_for_identity(identity)
        return Response(
            {
                "status": "success",
                "mode": result["mode"],
                "task_id": result["task"].pk,
                "match_status": status_result,
            }
        )

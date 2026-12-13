"""
Proposals from the background identity scan: "this unidentified group might be
that person".

Read-only plus four decision actions. A candidate is never created through the
API -- the scan writes them -- and accepting one is the only thing in the whole
feature that sets `FindingContext.of_identity`. Dismissing is the decision that
sets nothing: for a group that got its identity by another route, where accept is
refused and reject would be wrong.

Default listing is the pending ones, since that is the review queue. Pass
`verdict=all`, or a specific verdict, to see the rest.

    GET /finding-candidate/?of_identity=7&in_book_mn=belu-soconreal&stage=compared&limit=25

Reads stay at the project default -- the section chip needs the same counts, and
only the decisions are staff work.
"""

from django.db.models import Count, F, Prefetch, Q, Value
from django.db.models.functions import Coalesce, Left
from rest_framework.decorators import action
from rest_framework.exceptions import ParseError
from rest_framework.permissions import IsAdminUser
from rest_framework.response import Response
from rest_framework.viewsets import ReadOnlyModelViewSet

from vault.models import FindingCandidate, FindingOccurrence
from vault.pagination import OptInLimitOffsetPagination
from vault.serializers import (
    FindingCandidateBriefSerializer,
    FindingCandidateSerializer,
    FindingContextFatSerializer,
)
from vault.tools.decisions import (
    accept_candidate,
    bulk_decide_candidates,
    dismiss_candidate,
    reject_candidate,
)
from vault.tools.paths import coded_path_map
from vault.views.filters import filter_queryset_by_facet

RELATED = (
    "of_identity",
    "of_facet",
    "of_context__of_facet",
    "of_context__in_section__of_book",
)


class FindingCandidateViewSet(ReadOnlyModelViewSet):
    serializer_class = FindingCandidateSerializer
    pagination_class = OptInLimitOffsetPagination

    ORDERINGS = {
        # A compared proposal outranks a merely triaged one, and nulls_last is
        # what makes that true: Postgres sorts DESC as NULLS FIRST, and
        # probability is NULL until the compare pass has run, so a plain
        # '-probability' opens the column on the un-examined noise.
        "best": [
            F("probability").desc(nulls_last=True),
            F("triage_probability").desc(nulls_last=True),
            "id",
        ],
        "reading": ["in_book_mn", "in_section_pf", "id"],
        "newest": ["-suggested_at", "id"],
    }

    def get_serializer_class(self):
        if self.action == "list":
            return FindingCandidateBriefSerializer
        return super().get_serializer_class()

    def get_serializer_context(self):
        context = super().get_serializer_context()
        if self.request.query_params.get("include_dossier") == "1":
            context["include_dossier"] = True
        return context

    def get_queryset(self):
        if self.action == "list":
            queryset = (
                FindingCandidate.objects.select_related(*RELATED)
                # One multi-valued join, so the filtered count is exact;
                # distinct guards the day a second relation is annotated
                # alongside it.
                .annotate(
                    occurrence_count=Count("of_context__occurrences", distinct=True),
                    reasoning_preview=Left("reasoning", 240),
                )
                # The full reasoning runs to paragraphs and the evidence carries
                # the decisive quotes: both are the detail view's payload.
                .defer("reasoning", "evidence")
            )
        else:
            queryset = FindingCandidate.objects.select_related(
                *RELATED
            ).prefetch_related(
                Prefetch(
                    "of_context__occurrences",
                    # order_key, not in_block_pi: that is a string, so "10.p"
                    # would sort before "2.p" and the quotes would read out of
                    # order.
                    queryset=FindingOccurrence.objects.select_related(
                        "of_facet"
                    ).order_by("in_block__order_key", "id"),
                )
            )

        # The effective score: the close comparison once it has run, the coarse
        # triage score before that. Filtering probability alone would silently
        # drop every triage row.
        queryset = queryset.annotate(
            score=Coalesce("probability", "triage_probability", Value(0.0))
        )

        return self._filtered(queryset, self.request.query_params)

    def _filtered(self, queryset, params):
        verdicts = [
            v.strip() for v in (params.get("verdict__in") or "").split(",") if v.strip()
        ]
        if verdicts:
            queryset = queryset.filter(verdict__in=verdicts)
        else:
            verdict = params.get("verdict", FindingCandidate.Verdict.PENDING)
            if verdict != "all":
                queryset = queryset.filter(verdict=verdict)

        for param, field in (
            ("of_identity", "of_identity_id"),
            ("of_context", "of_context_id"),
            ("in_book_mn", "in_book_mn"),
            ("in_section_pf", "in_section_pf"),
        ):
            if params.get(param):
                queryset = queryset.filter(**{field: params[param]})

        stages = [s.strip() for s in (params.get("stage") or "").split(",") if s.strip()]
        if stages:
            queryset = queryset.filter(stage__in=stages)

        queryset = filter_queryset_by_facet(queryset, params.get("of_facet"))

        if params.get("min_probability"):
            try:
                floor = float(params["min_probability"])
            except (TypeError, ValueError):
                raise ParseError("min_probability must be a number")
            queryset = queryset.filter(score__gte=floor)

        q = (params.get("q") or "").strip()
        if q:
            # Both are forward FKs: single-valued joins, no fan-out, no
            # distinct() needed.
            queryset = queryset.filter(
                Q(of_context__name_probably__icontains=q)
                | Q(of_identity__name__icontains=q)
            )

        ordering = self.ORDERINGS.get(params.get("order"), self.ORDERINGS["best"])
        return queryset.order_by(*ordering)

    def list(self, request, *args, **kwargs):
        """
        DRF's own list, with the page's coded paths resolved before serializing.

        A section's coded path is an ltree ancestor walk, so forty rows rendered
        one at a time would be forty queries. This resolves the whole page in one.
        """
        queryset = self.filter_queryset(self.get_queryset())
        page = self.paginate_queryset(queryset)
        rows = page if page is not None else list(queryset)

        sections = [
            candidate.of_context.in_section
            for candidate in rows
            if candidate.of_context_id and candidate.of_context.in_section_id
        ]
        serializer = self.get_serializer(
            rows,
            many=True,
            context={
                **self.get_serializer_context(),
                "coded_paths": coded_path_map(sections),
            },
        )

        if page is not None:
            return self.get_paginated_response(serializer.data)
        return Response(serializer.data)

    @action(detail=True, methods=["post"], permission_classes=[IsAdminUser])
    def accept(self, request, pk=None):
        """
        POST -> links the group to the identity, exactly as link_identity would.

        Refused if the group has meanwhile acquired a different identity; the
        message names it.
        """
        result, error = accept_candidate(self.get_object(), user=request.user)
        if error:
            return Response({"error": error}, status=400)

        context = self.get_serializer_context()
        return Response(
            {
                "status": "success",
                "candidate": FindingCandidateSerializer(
                    result["candidate"], context=context
                ).data,
                "context": FindingContextFatSerializer(
                    result["context"], context=context
                ).data,
            }
        )

    @action(detail=True, methods=["post"], permission_classes=[IsAdminUser])
    def reject(self, request, pk=None):
        """
        POST -> turns the proposal down. The row stays, which is what stops the
        scan proposing the same pair again.
        """
        return self._decided(reject_candidate, request)

    @action(detail=True, methods=["post"], permission_classes=[IsAdminUser])
    def dismiss(self, request, pk=None):
        """
        POST -> settles the proposal with no operation attached: an accept that
        links nothing.

        The row leaves the pending queue and keeps the scan from proposing the
        pair again, and nothing else changes. For a finding already correctly
        linked by another route, where accept is refused by name and rejecting it
        would misstate what happened.
        """
        return self._decided(dismiss_candidate, request)

    def _decided(self, decide, request):
        result, error = decide(self.get_object(), user=request.user)
        if error:
            return Response({"error": error}, status=400)
        return Response(
            {
                "status": "success",
                "candidate": FindingCandidateSerializer(
                    result["candidate"], context=self.get_serializer_context()
                ).data,
            }
        )

    @action(detail=False, methods=["post"], permission_classes=[IsAdminUser])
    def bulk_decide(self, request):
        """
        POST {"candidate_ids": [4, 9, 12], "verdict": "accepted"}

        Verdict is one of accepted, rejected, dismissed. Settles several at once,
        which is the point of the whole feature: ten chapters in one go. Each is
        decided on its own, so one refusal does not undo the others -- `failed`
        maps the ids that did not go through to why.
        """
        result, error = bulk_decide_candidates(
            request.data.get("candidate_ids"),
            request.data.get("verdict"),
            user=request.user,
        )
        if error:
            return Response({"error": error}, status=400)

        return Response(
            {
                "status": "success",
                "decided_ids": result["decided_ids"],
                "failed": result["failed"],
                "verdict": result["verdict"],
            }
        )

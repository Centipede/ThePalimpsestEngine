"""
The structure endpoints: a book's table of contents, its sections, and the
section a reader has open.

Every prefetch in here is load-bearing. The table of contents of a real book is
hundreds of sections, and the section payload nests findings inside contexts
inside facets -- so a transcription of these views without its `Prefetch` blocks
gives a correct payload and a response time that makes the app unusable. The
`assertNumQueries` tests exist for the same reason: this is the property that
degrades silently.
"""

from django.db.models import Prefetch
from django.shortcuts import get_object_or_404
from rest_framework.exceptions import APIException, ParseError
from rest_framework.response import Response
from rest_framework.views import APIView

from vault.models import (
    Book,
    EssentialDigest,
    EssentialOutline,
    FindingOccurrence,
    LSContent,
    LSSection,
    LSSegment,
    SectionInfoRecord,
)
from vault.serializers import (
    BookSerializer,
    EssentialDigestDetailSerializer,
    EssentialOutlineSerializer,
    FindingOccurrenceSerializer,
    LSContentFatSerializer,
    LSContentSerializer,
    LSFlowSerializer,
    LSSectionFatSerializer,
    LSSectionSerializer,
    LSSegmentFatSerializer,
)
from vault.studyrefs import study_prefetches
from vault.tools import trees
from vault.tools.decisions import pending_candidate_counts
from vault.tools.paths import coded_path_map


def _flag(params, name, *aliases):
    """A '1' query parameter, under any of the names it has been called."""
    for key in (name, *aliases):
        if params.get(key) == "1":
            return True
    return False


def _csv(params, name):
    """A comma-separated query parameter as a list of non-empty tokens."""
    return [token.strip() for token in (params.get(name) or "").split(",") if token.strip()]


class BookStructureView(APIView):
    """
    GET /book/<mn>/structure/ -> {book, flows: [{name, properties, tree}]}

    The table of contents. `main` comes first if there is one, because that is
    the flow a reader opens; the rest follow in their own order.

    `tree_depth` is what makes this expensive or cheap. At 0 no tree is built at
    all. Above 0 the whole book's sections are fetched **once**, ordered, with
    every prefetch the requested flags need attached, and indexed by parent --
    so the recursion in the serializer walks a dict. Recursing with `children()`
    instead is one ltree query per node.
    """

    def get(self, request, bookmn):
        params = request.query_params

        tree_depth = self._tree_depth(params)
        pageinfo = _flag(params, "pageinfo")
        pm = _flag(params, "pm")

        context = {
            "request": request,
            "tree_depth": tree_depth,
            # The reader's own notes, conversations and questions, attached to
            # the book and to each section. Null in the payload unless asked
            # for; see vault/studyrefs.py.
            "qas": _flag(params, "qas"),
            "conversations": _flag(params, "conversations"),
            "studynotes": _flag(params, "studynotes"),
            "ref_title": _flag(params, "ref_title"),
            "pageinfo": pageinfo,
            "path_coded": _flag(params, "path_coded"),
            "pm": pm,
        }

        # The reader's references, for the book itself. Built here and again
        # for the sections below rather than once and shared: a Prefetch carries
        # the queryset it will run and Django rewrites it in place while
        # resolving, so one instance must not be handed to two querysets. The
        # reverse accessors happen to be named the same on Book and LSSection,
        # which is why one builder serves both.
        book = get_object_or_404(
            Book.objects.select_related("by_author").prefetch_related(
                "topics",
                "by_authors",
                "facetapplications",
                *study_prefetches(context),
            ),
            machine_name=bookmn,
        )

        if not book.flows.filter(name="main").exists():
            # A book with no main flow has no table of contents to show, and the
            # frontend reads flows[0].tree. Saying so beats serving {flows: []}.
            raise APIException(
                detail=f"Book '{bookmn}' has no 'main' flow, so it has no reading order."
            )

        flows = book.flows.filter(name="main") | book.flows.exclude(name="main")

        if tree_depth > 0:
            sections = self._all_sections(
                book,
                pageinfo=pageinfo,
                pm=pm,
                references=study_prefetches(context),
            )
            context["sections_by_parent"] = trees.index_sections_by_parent(sections)
            context["sections_pool"] = trees.pool_by_id(sections)
            if context["path_coded"]:
                # One query for every section's coded path. Without this the
                # serializer walks ancestors() per node, which is one query per
                # chapter -- the exact shape the query-count test guards.
                context["coded_paths"] = coded_path_map(sections)

        return Response(
            {
                "book": BookSerializer(book, context=context).data,
                "flows": LSFlowSerializer(flows, many=True, context=context).data,
            }
        )

    @staticmethod
    def _tree_depth(params):
        try:
            return int(params.get("tree_depth", "0"))
        except (TypeError, ValueError):
            raise ParseError("tree_depth must be an integer")

    @staticmethod
    def _all_sections(book, *, pageinfo, pm, references=()):
        """
        Every section of the book, in reading order, fetched once.

        The ordering is LSSection.Meta's -- order_key then path_full -- and it is
        what makes the parent index come out in reading order within each group.
        """
        sections = book.sections.all().order_by("order_key", "path_full")

        if pageinfo:
            # The chain from a section to the page it starts on:
            # section -> content -> block -> content area -> page. Four joins,
            # one query, instead of four per section.
            sections = sections.select_related(
                "first_real_content__first_real_block__in_ts_carea__of_page",
                "last_real_content__last_real_block__in_ts_carea__of_page",
            )

        if pm:
            sections = sections.prefetch_related(
                Prefetch(
                    "inforecords",
                    queryset=SectionInfoRecord.objects.filter(
                        kind=SectionInfoRecord.Kind.PROCESSING_MANIFEST
                    ),
                    to_attr="prefetched_manifest",
                )
            )

        if references:
            # Three queries for the reader's references across the whole book,
            # instead of three per section.
            sections = sections.prefetch_related(*references)

        return list(sections)


class SectionBatchView(APIView):
    """
    GET  /book/<mn>/sections/?paths=main.ch1,main.ch2
    POST /book/<mn>/sections/  {"paths": [...]}

    Several sections by path. POST exists because a reader deep in a long book
    can ask for more paths than fit in a URL.
    """

    def get(self, request, bookmn):
        return self._respond(
            bookmn,
            paths=_csv(request.query_params, "paths"),
            path_coded=_flag(request.query_params, "path_coded", "code"),
            real_content=_flag(request.query_params, "real_content"),
        )

    def post(self, request, bookmn):
        paths = request.data.get("paths", [])
        if not isinstance(paths, list):
            return Response({"error": "paths must be a list"}, status=400)
        return self._respond(
            bookmn,
            paths=paths,
            # Booleans in a JSON body, not the '1' strings a query string
            # carries.
            path_coded=bool(request.data.get("path_coded", request.data.get("code"))),
            real_content=bool(request.data.get("real_content")),
        )

    @staticmethod
    def _respond(bookmn, *, paths, path_coded, real_content):
        book = get_object_or_404(Book, machine_name=bookmn)
        sections = book.sections.filter(path_full__in=paths)

        if real_content:
            sections = sections.select_related(
                "first_real_content__first_real_block__in_ts_carea__of_page",
                "last_real_content__last_real_block__in_ts_carea__of_page",
            )

        serializer = LSSectionSerializer(
            sections,
            many=True,
            context={"path_coded": path_coded, "real_content": real_content},
        )
        return Response(serializer.data)


class BookSectionView(APIView):
    """
    GET /book/<mn>/section/<pf>/ -> {section, segments, contents}

    The section a reader has open: the biggest payload in the system, and the
    one every flag on it is there to keep from being bigger.
    """

    def get(self, request, bookmn, secpf):
        params = request.query_params
        pageinfo = _flag(params, "pageinfo")
        sec_info = _csv(params, "sec_info")

        context = {
            "request": request,
            "sec_info": sec_info,
            "seg_info": _csv(params, "seg_info"),
            "cont_info": _csv(params, "cont_info"),
            "pageinfo": pageinfo,
            # 'code' is the shorter spelling the batch endpoint uses; both are
            # accepted here because the frontend sends both, from two call sites.
            "path_coded": _flag(params, "path_coded", "code"),
            "ancestors": _flag(params, "ancestors"),
        }

        book = get_object_or_404(Book, machine_name=bookmn)
        section = get_object_or_404(
            self._section_queryset(book, pageinfo=pageinfo), path_full=secpf
        )

        if context["path_coded"] and context["ancestors"]:
            # The breadcrumb is every ancestor, each of which would otherwise
            # walk its own ancestors() for its coded path.
            context["coded_paths"] = coded_path_map(list(section.ancestors()))

        if "findings" in sec_info:
            # The "Leopold I (3/72)" chip on every grouped finding in the
            # chapter. The contexts are already prefetched, so the list is free,
            # and two aggregate queries then cover the whole page -- counting
            # inside the context serializer would be one query per group. Nobody
            # who did not ask for findings pays for it.
            context["candidate_counts"] = pending_candidate_counts(
                list(section.findingcontexts.all())
            )

        cont_info = _csv(params, "cont_info")

        contents = section.contents_ordered().prefetch_related(
            "inforecords",
            "findingoccurrences",
            "findingoccurrences__of_context",
            "findingoccurrences__of_facet",
        )
        if "essentials" in cont_info:
            # One query each for the whole chapter's block digests and outlines.
            # The serializer reads them with .all(), which is what lets these
            # replace two queries per paragraph.
            contents = contents.prefetch_related(
                "essentialdigests", "essentialoutlines"
            )
        if pageinfo:
            contents = contents.select_related(
                "first_real_block__in_ts_carea__of_page",
                "last_real_block__in_ts_carea__of_page",
            )

        return Response(
            {
                "section": LSSectionFatSerializer(section, context=context).data,
                "segments": LSSegmentFatSerializer(
                    section.root_segments, many=True, context=context
                ).data,
                "contents": LSContentFatSerializer(
                    contents, many=True, context=context
                ).data,
            }
        )

    @staticmethod
    def _section_queryset(book, *, pageinfo):
        queryset = book.sections.prefetch_related(
            "inforecords",
            "findingoccurrences",
            "findingoccurrences__of_facet",
            "findingcontexts__of_facet",
            "findingcontexts__of_identity",
            "findingcontexts__occurrences",
            "findingcontexts__occurrences__of_facet",
            # is_root and owned_by=None: the book's own top-level segmentation,
            # not a reader's private one. The serializer recurses into children
            # from each root.
            Prefetch(
                "segments",
                queryset=LSSegment.objects.filter(
                    is_root=True, owned_by=None
                ).prefetch_related("inforecords"),
                to_attr="root_segments",
            ),
        )
        if pageinfo:
            queryset = queryset.select_related(
                "first_real_content__first_real_block__in_ts_carea__of_page",
                "last_real_content__last_real_block__in_ts_carea__of_page",
            )
        return queryset


class BookSectionSurroundingContentView(APIView):
    """
    GET /book/<mn>/section/<pf>/fetch_surrounding_content/

    The blocks around a given one, by position in the section, for the reader
    that shows a finding's quote in context.

    Either `?indices=4,5,6`, or `?path_id=34.p&before=2&after=2`. An index
    outside the section is answered with `{"index": n, "content": null}` rather
    than dropped, so the caller can tell "there is nothing there" from "the
    server skipped it" -- the frontend's SurroundingContentItem types it that way.
    """

    def get(self, request, bookmn, secpf):
        book = get_object_or_404(Book, machine_name=bookmn)
        section = get_object_or_404(LSSection, of_book=book, path_full=secpf)

        # One query for the section's blocks as (id, path_id) pairs: the whole
        # view is positional, so the bodies are only needed for the few that are
        # actually asked for.
        positions = list(section.contents_ordered().values_list("id", "path_id"))
        content_ids = [row[0] for row in positions]
        path_ids = [row[1] for row in positions]

        indices, error = self._indices(request, path_ids)
        if error:
            return Response({"error": error}, status=400)

        wanted = [
            content_ids[index] for index in indices if 0 <= index < len(content_ids)
        ]
        by_id = {
            content.id: content for content in LSContent.objects.filter(id__in=wanted)
        }

        results = []
        for index in indices:
            content = (
                by_id.get(content_ids[index])
                if 0 <= index < len(content_ids)
                else None
            )
            results.append(
                {
                    "index": index,
                    "content": (
                        LSContentSerializer(content).data if content else None
                    ),
                }
            )
        return Response(results)

    @staticmethod
    def _indices(request, path_ids):
        params = request.query_params
        raw = params.get("indices")
        if raw:
            try:
                return [int(i.strip()) for i in raw.split(",") if i.strip()], None
            except ValueError:
                return None, "indices must be a comma-separated list of integers"

        path_id = params.get("path_id")
        try:
            before = int(params.get("before", 0))
            after = int(params.get("after", 0))
        except (TypeError, ValueError):
            return None, "before and after must be integers"

        if path_id not in path_ids:
            return None, "path_id not found in section"

        index = path_ids.index(path_id)
        return list(range(index - before, index + after + 1)), None


class BookSectionInfoRecordsView(APIView):
    """
    GET /book/<mn>/section/<pf>/info/ -> {essentials, findings}

    The section's own essentials and its section-level findings, on their own.
    The info pane opens this when a reader expands it, which is why the digest
    comes in its detail form here -- the `own_*` fields, which the structure
    payloads deliberately leave out -- and why it is a separate call at all.
    """

    def get(self, request, bookmn, secpf):
        book = get_object_or_404(Book, machine_name=bookmn)
        section = get_object_or_404(
            LSSection.objects.prefetch_related(
                # in_block__isnull: the section's own digest and outline, not
                # its blocks'.
                Prefetch(
                    "essentialdigests",
                    queryset=EssentialDigest.objects.filter(in_block__isnull=True),
                ),
                Prefetch(
                    "essentialoutlines",
                    queryset=EssentialOutline.objects.filter(in_block__isnull=True),
                ),
                Prefetch(
                    "findingoccurrences",
                    queryset=FindingOccurrence.objects.filter(
                        scope=FindingOccurrence.Scope.SECTION,
                        subquery_tag__in=[
                            "section_one",
                            "section_few",
                            "section_many",
                        ],
                    ).select_related("of_facet"),
                ),
            ),
            of_book=book,
            path_full=secpf,
        )

        digests = list(section.essentialdigests.all())
        outlines = list(section.essentialoutlines.all())

        findings = {"section_one": {}, "section_few": {}, "section_many": {}}
        for occurrence in section.findingoccurrences.all():
            facet = (
                occurrence.of_facet.machine_name_plural
                if occurrence.of_facet
                else "unknown"
            )
            findings[occurrence.subquery_tag].setdefault(facet, []).append(
                FindingOccurrenceSerializer(
                    occurrence, context={"request": request}
                ).data
            )

        return Response(
            {
                "essentials": {
                    "digest": (
                        EssentialDigestDetailSerializer(digests[0]).data
                        if digests
                        else None
                    ),
                    "outline": (
                        EssentialOutlineSerializer(outlines[0]).data
                        if outlines
                        else None
                    ),
                },
                "findings": findings,
            }
        )

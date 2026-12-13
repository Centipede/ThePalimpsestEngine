"""
Corpus search: Postgres full-text, scoped to what the reader picked.

One endpoint. The request carries a `corpus` -- the picking operator the search
screen built -- and an expression; this view wraps them into the four-step
operator graph and reads the content blocks out of the far end.
"""

from rest_framework import status
from rest_framework.exceptions import ParseError
from rest_framework.response import Response
from rest_framework.views import APIView

from django.db.models import prefetch_related_objects

from vault.serializers import InSectionSerializer
from vault.tools.corpus import operators
from vault.tools.corpus.types import (
    ConversionOperator,
    QuerysetsData,
    RepresentationOperator,
    SearchPostgresFTS,
    SequenceOperator,
)

DEFAULT_NUM_RESULTS = 100


class SearchCorpusView(APIView):
    """
    POST /search/corpus/ {"expression": "...", "style": "plain", "corpus": {...}}

    An absent expression or an absent corpus both answer `{"hits": []}` rather
    than an error. **For the corpus that is deliberate**: no corpus means no
    scope, and searching the whole library because the reader had selected
    nothing would be the one answer they did not ask for.
    """

    def post(self, request):
        expression = request.data.get("expression")
        corpus = request.data.get("corpus")
        style = request.data.get("style", "plain")

        try:
            num_results = int(request.data.get("num_results", DEFAULT_NUM_RESULTS))
        except (TypeError, ValueError):
            num_results = DEFAULT_NUM_RESULTS

        if not expression or not corpus:
            return Response({"hits": []})

        try:
            graph = SequenceOperator(
                op_kind="sequence",
                operators=[
                    # 1. What the reader picked.
                    operators.parse(corpus),
                    # 2. Resolved down to sections: a picked author means every
                    #    section of every book they wrote.
                    ConversionOperator(
                        op_kind="conversion",
                        conversion="descendants",
                        input_types=["author", "book", "section"],
                        output_type="section",
                    ),
                    # 3. As querysets, because that is what a search can scope
                    #    itself by without loading the ids.
                    RepresentationOperator(
                        op_kind="representation", representation="querysets"
                    ),
                    # 4. The search itself, answering in content blocks.
                    SearchPostgresFTS(
                        op_kind="search_postgres_fts",
                        query=expression,
                        fts_style=style,
                        num_results=num_results,
                        input_types=["section"],
                        output_type="content",
                    ),
                ],
            )
            result = operators.evaluate(graph)
        except operators.NotMigrated as exc:
            # A corpus naming an operator this backend does not have -- fuzzy or
            # semantic search. 501 with the reason, not 400: the request was
            # perfectly well formed, and not `{"hits": []}` either, which would
            # read as "the corpus contains no match" and be a lie about the
            # library. NotMigrated subclasses NotImplementedError, which DRF has
            # no handler for, so converting it here is what keeps it off the 500
            # path.
            return Response(
                {"error": "not migrated", "detail": str(exc)},
                status=status.HTTP_501_NOT_IMPLEMENTED,
            )
        except Exception as exc:
            # Pydantic validation of the corpus, mostly: the body is the
            # caller's, so this is a 400 with what was wrong.
            raise ParseError(detail=str(exc))

        if not isinstance(result, QuerysetsData) or result.content_qs is None:
            return Response({"hits": []})

        blocks = result.content_qs

        # One query for every hit's book, author and page, instead of three per
        # hit. The queryset is already sliced, so this is prefetch_related_objects
        # on the evaluated list rather than a prefetch on the queryset.
        prefetch_related_objects(
            blocks,
            "in_section__of_book__by_author",
            "first_real_block__in_ts_carea__of_page",
        )

        return Response({"hits": [self._hit(block) for block in blocks]})

    @staticmethod
    def _hit(block):
        book = block.in_section.of_book
        return {
            "in_book": book.id,
            "by_author": book.by_author_id,
            "in_section": InSectionSerializer(block.in_section).data,
            "in_block": block.id,
            "in_block_pi": block.path_id,
            # 0, not null, when the block has no page: the frontend types
            # on_page as a number and prints it.
            "on_page": (
                block.first_real_block.in_ts_carea.of_page.page_number
                if block.first_real_block is not None
                else 0
            ),
            "published": book.published,
            "book_thumbnail_url": book.get_thumbnail_url(),
            # Annotated by the search: Postgres's own <em> marks, computed in
            # the same pass as the rank.
            "html_highlighted": block.highlighted,
            "rank": block.rank,
        }

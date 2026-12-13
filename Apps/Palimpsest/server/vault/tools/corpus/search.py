"""
Postgres full-text search, scoped to a corpus.

Two searches, both the same shape: take a queryset that defines the scope, build
one `SearchQuery` **per language present in that scope**, and rank with the
stemming rules of the language each row is actually in. Searching Danish text
with English rules finds almost nothing, which is why this is not one query with
one config.

Three filters are applied before any ranking, and they are the reason a search
over a whole library is usable at all:

  * sections whose `content_hints` say `ignore_in_search` are excluded;
  * blocks whose page is a table of contents or an index are excluded -- a page
    with a `category` other than 'text';
  * a block with no page at all is kept, because a missing page is unknown
    rather than disqualifying.

`highlighted` comes from `SearchHeadline`, so the `<em>` marks are Postgres's,
computed in the same pass as the rank.
"""

from django.contrib.postgres.search import SearchHeadline, SearchQuery, SearchRank
from django.db.models import Case, F, FloatField, Q, TextField, Value, When

from vault.models import LSContent
from vault.tools.languages import POSTGRES_FTS_CONFIGS, postgres_fts_config

# A language is searchable exactly when there is a Postgres configuration for
# it. The old code kept a separate list of two codes, which meant a book tagged
# with the correct ISO 'da' was silently dropped from every search while 'dk'
# worked. Deriving it from the one table cannot drift.
KNOWN_LANGUAGES = tuple(POSTGRES_FTS_CONFIGS)


def _languages_in(queryset, field):
    found = queryset.values_list(field, flat=True).distinct()
    return [language for language in found if language in KNOWN_LANGUAGES]


def search_content_in_sections(query, num_results, search_type, section_queryset):
    """Rank LSContent blocks within a corpus-defined section queryset."""
    languages = _languages_in(section_queryset, "of_book__language")

    base = (
        LSContent.objects.filter(
            in_section__in=section_queryset,
            in_section__of_book__language__in=languages,
        )
        .filter(in_section__content_hints__ignore_in_search=False)
        # A block with no page is kept; a block on a non-text page is not.
        .filter(
            Q(first_real_block__in_ts_carea__of_page__isnull=True)
            | Q(
                first_real_block__in_ts_carea__of_page__content_hints__category="text"
            )
        )
    )

    order = (
        "in_section__of_book__by_author__abbrev",
        "in_section__of_book__abbrev",
        "path_id",
    )

    if query:
        search_filter = Q()
        rank_cases, headline_cases = [], []

        for language in languages:
            fts = SearchQuery(
                query, search_type=search_type, config=postgres_fts_config(language)
            )
            search_filter |= Q(
                in_section__of_book__language=language, search_pg_fts=fts
            )
            rank_cases.append(
                When(
                    in_section__of_book__language=language,
                    then=SearchRank("search_pg_fts", fts),
                )
            )
            headline_cases.append(
                When(
                    in_section__of_book__language=language,
                    then=SearchHeadline(
                        "content_text",
                        fts,
                        start_sel="<em>",
                        stop_sel="</em>",
                        highlight_all=True,
                    ),
                )
            )

        queryset = (
            base.filter(search_filter)
            .annotate(
                highlighted=Case(
                    *headline_cases, default=F("content_text"), output_field=TextField()
                ),
                rank=Case(
                    *rank_cases, default=Value(0.0), output_field=FloatField()
                ),
            )
            .order_by("-rank", *order)
            .distinct()
        )
    else:
        # No expression: the corpus itself is the answer, unranked. The
        # annotations are still added so the caller reads one shape either way.
        queryset = (
            base.annotate(
                highlighted=F("content_text"),
                rank=Value(0.0, output_field=FloatField()),
            )
            .order_by(*order)
            .distinct()
        )

    if num_results is not None:
        queryset = queryset[:num_results]
    return queryset


def search_searchblocks(query, num_results, search_type, searchblock_queryset):
    """
    The same, over SearchBlock rows.

    The language is on the block itself here, not reached through the book:
    a search block is built with its source book's language copied onto it.
    """
    languages = _languages_in(searchblock_queryset, "language")

    base = searchblock_queryset.exclude(
        of_section__content_hints__ignore_in_search=True
    ).exclude(
        of_section_info__of_section__content_hints__ignore_in_search=True
    ).exclude(
        first_included__in_section__content_hints__ignore_in_search=True
    ).filter(
        Q(first_included__first_real_block__in_ts_carea__of_page__isnull=True)
        | Q(
            first_included__first_real_block__in_ts_carea__of_page__content_hints__category="text"
        )
    )

    order = (
        "of_section__of_book__by_author__abbrev",
        "of_section__of_book__abbrev",
        "order_key",
    )

    if query:
        search_filter = Q()
        rank_cases, headline_cases = [], []

        for language in languages:
            fts = SearchQuery(
                query, search_type=search_type, config=postgres_fts_config(language)
            )
            search_filter |= Q(language=language, search_pg_fts=fts)
            rank_cases.append(
                When(language=language, then=SearchRank("search_pg_fts", fts))
            )
            headline_cases.append(
                When(
                    language=language,
                    then=SearchHeadline(
                        "text",
                        fts,
                        start_sel="<em>",
                        stop_sel="</em>",
                        highlight_all=True,
                    ),
                )
            )

        queryset = (
            base.filter(search_filter)
            .annotate(
                highlighted=Case(
                    *headline_cases, default=F("text"), output_field=TextField()
                ),
                rank=Case(
                    *rank_cases, default=Value(0.0), output_field=FloatField()
                ),
            )
            .order_by("-rank", *order)
            .distinct()
        )
    else:
        queryset = (
            base.annotate(
                highlighted=F("text"), rank=Value(0.0, output_field=FloatField())
            )
            .order_by(*order)
            .distinct()
        )

    if num_results is not None:
        queryset = queryset[:num_results]
    return queryset

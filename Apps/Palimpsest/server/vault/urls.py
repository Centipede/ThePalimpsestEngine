"""
Every vault route, mounted once at /api/vault/.

Resource names are singular (author, topic, book, facet-query, found-identity)
to match what the Vue app already sends through the proxy rewrite, and there is
no version segment. The frontend still sends `/testbooks/api/v1/...`; the Vite
dev server and nginx rewrite that prefix to this one, so no component holds a
path that changes -- see Documentation/Planning/BackendMigration.md.

Two ordering rules, and both matter:

  * **A 501 route that shadows a real one comes first.** None does today:
    `facet-query/<pk>/populate/` used to, and is now a real action on the
    viewset. Should another be added, it has to be matched before the router's
    detail route would swallow it as an unknown action.
  * **The catch-all is last.** Anything under /api/vault/ that is not above
    answers 501 with its own path, rather than an HTML 404 that looks like a
    routing bug.

The 501s are not placeholders to be forgotten. Each one names what is missing,
because a staff user will press the button, and the reason string is the whole
user experience of a feature that is not here.
"""

from django.urls import include, path
from rest_framework.routers import DefaultRouter

from vault import views
from vault.auth import ObtainAuthTokenAndInfo
from vault.compat import NotMigratedReasonView, NotMigratedView

router = DefaultRouter()
router.register(r"author", views.AuthorViewSet, basename="author")
router.register(r"topic", views.TopicViewSet, basename="topic")
router.register(r"book", views.BookViewSet, basename="book")
router.register(r"facet-query", views.FacetQueryViewSet, basename="facet-query")
router.register(
    r"facet-application", views.FacetApplicationViewSet, basename="facet-application"
)
router.register(r"found-identity", views.FoundIdentityViewSet, basename="found-identity")
router.register(
    r"finding-context", views.FindingContextViewSet, basename="finding-context"
)
router.register(
    r"finding-occurrence", views.FindingOccurrenceViewSet, basename="finding-occurrence"
)
router.register(
    r"finding-candidate", views.FindingCandidateViewSet, basename="finding-candidate"
)

# --- the routes that still need a model -------------------------------------
#
# Spelled out one by one, with a reason each, rather than left to the catch-all:
# both of these are buttons in the staff UI.
#
# **There used to be three reasons here, and two of them are gone.** NEEDS_WORKER
# and NEEDS_SCAN described routes that only had to write a row and leave it for a
# background process -- and the runner is that process, so those four routes are
# implemented now (two section buttons, two identity ones) and answer for real.
# Section 14 of the migration document asks for exactly this: amend the strings
# as each route gains its implementation, so that a 501 from `vault` keeps
# meaning "not built" and never comes to mean "no key".
#
# What is left needs a model IN THE REQUEST, generating records and handing them
# straight back with nothing to queue. The facet editor's "draft these prompts"
# button was the other one, and in December 2026 it answers for real -- as a
# `populate` action on the viewset, which is why it is no longer listed here and
# why the ordering rule above now concerns one route rather than two. The
# per-block gather was left where it is on purpose: the pipeline now gathers over
# six phases at three levels, and a synchronous button that does one block of it
# no longer earns its place.

NEEDS_MODEL = (
    "This needs a language model, which is not part of this backend yet. "
    "The records it would write are generated, not derived."
)

not_migrated = [
    # The per-block one, which the old server ran synchronously in the request.
    path(
        "book/<slug:bookmn>/section/<str:secpf>/content/<str:blockpi>/maintenance/job/run_gather_info",
        NotMigratedReasonView.as_view(reason=NEEDS_MODEL),
        name="content-run-gather-info",
    ),
]

# --- the book and section routes --------------------------------------------
#
# Not on the book router as @actions: `secpf` is a dotted ltree path
# ('main.del1.kap1'), which DRF's own URL generation does not produce, and these
# are nested two deep. Spelling them out keeps the path patterns readable and
# the section path a single captured string.
#
# <str:secpf> rather than <path:...>: a section path contains dots but never a
# slash, and <path:> would swallow the trailing segments that name the action.

SECTION = "book/<slug:bookmn>/section/<str:secpf>"

book_and_section = [
    path(
        "book/<slug:bookmn>/structure/",
        views.BookStructureView.as_view(),
        name="book-structure",
    ),
    path(
        "book/<slug:bookmn>/sections/",
        views.SectionBatchView.as_view(),
        name="book-sections",
    ),
    path(f"{SECTION}/", views.BookSectionView.as_view(), name="book-section"),
    path(
        f"{SECTION}/fetch_surrounding_content/",
        views.BookSectionSurroundingContentView.as_view(),
        name="section-surrounding-content",
    ),
    path(
        f"{SECTION}/info/",
        views.BookSectionInfoRecordsView.as_view(),
        name="section-info",
    ),
    path(
        f"{SECTION}/active_background_task/",
        views.SectionActiveBackgroundTaskView.as_view(),
        name="section-active-background-task",
    ),
    path(
        f"{SECTION}/maintenance/essentials_pyramid_status",
        views.SectionEssentialsPyramidStatusView.as_view(),
        name="section-pyramid-status",
    ),
    path(
        f"{SECTION}/maintenance/remove_records",
        views.SectionRemoveRecordsView.as_view(),
        name="section-remove-records",
    ),
    # The two buttons that start background work. No trailing slash: these are
    # the paths the Vue app sends, and the proxy rewrites only the prefix.
    path(
        f"{SECTION}/maintenance/job/start_gather_info",
        views.SectionStartGatherInfoView.as_view(),
        name="section-start-gather-info",
    ),
    path(
        f"{SECTION}/maintenance/job/start_essentials_pyramid",
        views.SectionStartEssentialsPyramidView.as_view(),
        name="section-start-essentials-pyramid",
    ),
    path(
        f"{SECTION}/content/<str:blockpi>/finding-occurrence/",
        views.FindingOccurrenceNestedCreateView.as_view(),
        name="content-finding-occurrence",
    ),
]

urlpatterns = [
    path("auth/", ObtainAuthTokenAndInfo.as_view(), name="auth"),
    path("search/corpus/", views.SearchCorpusView.as_view(), name="search-corpus"),
    path("lookup/wikidata/", views.LookupWikidataView.as_view(), name="lookup-wikidata"),
    # Before the router and before the section routes, so a specific path is
    # never shadowed by a general one.
    *not_migrated,
    *book_and_section,
    path("", include(router.urls)),
    # Last.
    path("<path:unmatched>", NotMigratedView.as_view(), name="not-migrated"),
]

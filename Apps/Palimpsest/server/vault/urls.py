"""
Every vault route, mounted once at /api/vault/.

Resource names are singular (author, topic, book, facet-query, found-identity)
to match what the Vue app already sends through the proxy rewrite, and there is
no version segment. The frontend still sends `/testbooks/api/v1/...`; the Vite
dev server and nginx rewrite that prefix to this one, so no component holds a
path that changes -- see Documentation/Planning/BackendMigration.md.

Two ordering rules, and both matter:

  * **The 501 routes come before the ones they shadow.** `facet-query/<pk>/
    populate/` has to be matched before the router's detail route would swallow
    it as an unknown action.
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

# --- the routes that need a model or a worker -------------------------------
#
# Spelled out one by one, with a reason each, rather than left to the catch-all:
# every one of these is a button in the staff UI.

NEEDS_WORKER = (
    "This needs the background worker, which is not part of this backend yet. "
    "The work it would queue is a run of language-model calls over the "
    "section; nothing here can make them."
)
NEEDS_MODEL = (
    "This needs a language model, which is not part of this backend yet. "
    "The records it would write are generated, not derived."
)
NEEDS_SCAN = (
    "This needs the background identity scan, which is not part of this "
    "backend yet. The identities and groups already found are all readable, and "
    "the proposals the old server made can still be decided -- it is only new "
    "scanning that is unavailable."
)

not_migrated = [
    # The facet editor's "draft these prompts for me" button.
    path(
        "facet-query/<int:pk>/populate/",
        NotMigratedReasonView.as_view(reason=NEEDS_MODEL),
        name="facet-query-populate",
    ),
    # The two section maintenance buttons that start work.
    path(
        "book/<slug:bookmn>/section/<str:secpf>/maintenance/job/start_gather_info",
        NotMigratedReasonView.as_view(reason=NEEDS_WORKER),
        name="section-start-gather-info",
    ),
    path(
        "book/<slug:bookmn>/section/<str:secpf>/maintenance/job/start_essentials_pyramid",
        NotMigratedReasonView.as_view(reason=NEEDS_WORKER),
        name="section-start-essentials-pyramid",
    ),
    # The per-block one, which the old server ran synchronously in the request.
    path(
        "book/<slug:bookmn>/section/<str:secpf>/content/<str:blockpi>/maintenance/job/run_gather_info",
        NotMigratedReasonView.as_view(reason=NEEDS_MODEL),
        name="content-run-gather-info",
    ),
    # The identity work area's two write buttons.
    path(
        "found-identity/<int:pk>/start_scan/",
        NotMigratedReasonView.as_view(reason=NEEDS_SCAN),
        name="found-identity-start-scan",
    ),
    path(
        "found-identity/<int:pk>/rebuild_dossier/",
        NotMigratedReasonView.as_view(reason=NEEDS_MODEL),
        name="found-identity-rebuild-dossier",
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

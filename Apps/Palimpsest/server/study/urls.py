"""
Every study route, mounted once at /api/study/.

Resource names match what the Vue app already sends through the proxy rewrite --
`study-notes` plural, `question-answer` and `conversation` singular,
`annotation/purpose` with a slash in the middle. They are not tidy and they are
not going to be tidied: the frontend is in production use and these strings are
the contract. There is no version segment.

Only the endpoints the Vue app actually calls are here. The rest of the old
server's study API -- pen annotations and a note's saved search hits -- belonged
to the C++/Qt iPad client, and is not ported; see study/models/__init__.py.

Two ordering rules, both the same as vault/urls.py:

  * **The 501 routes come before the ones they shadow.** `conversation/<pk>/
    condense_context/` has to match before the router would try to read
    `condense_context` as a detail lookup.
  * **The catch-all is last**, so an unported study path answers 501 naming
    itself rather than an HTML 404 that looks like a routing bug.

The 501s are not placeholders to forget. Every one is a button in the reading
UI, and the reason string is the whole experience of pressing it. Two of the six
have since become real views -- asking the corpus and starting a conversation
with it -- and they answer the same 501, with the same sentence, when no provider
key is configured.
"""

from django.urls import include, path
from rest_framework.routers import DefaultRouter

from study import views
from vault.compat import NotMigratedReasonView, NotMigratedView

router = DefaultRouter()
router.register(
    r"annotation/purpose", views.AnnotationPurposeViewSet, basename="annotationpurpose"
)
router.register(r"study-notes", views.StudyNoteViewSet, basename="studynote")
router.register(
    r"question-answer", views.QuestionAnswerViewSet, basename="questionanswer"
)
router.register(
    r"question-answer-ref",
    views.QuestionAnswerRefViewSet,
    basename="questionanswerref",
)
router.register(r"conversation", views.ConversationViewSet, basename="conversation")
router.register(
    r"conversation-ref", views.ConversationRefViewSet, basename="conversationref"
)
router.register(
    r"conversation-turn", views.ConversationTurnViewSet, basename="conversationturn"
)

# --- the nested resource ----------------------------------------------------
#
# One nested resource, spelled out rather than generated. drf-nested-routers
# would do this in two lines and add a dependency for it; four explicit paths
# cost less and read better. The viewset methods are mapped by hand, which is all
# a router does.

NOTE_REFS = "study-notes/<int:studynote_pk>/references/"

nested = [
    path(
        NOTE_REFS,
        views.StudyNoteRefViewSet.as_view({"get": "list", "post": "create"}),
        name="studynote-references-list",
    ),
    path(
        f"{NOTE_REFS}<int:pk>/",
        views.StudyNoteRefViewSet.as_view(
            {
                "get": "retrieve",
                "put": "update",
                "patch": "partial_update",
                "delete": "destroy",
            }
        ),
        name="studynote-references-detail",
    ),
]

# --- the routes that need a language model ----------------------------------
#
# Every one of these ends in a call to a model provider on the old server, and
# none of them is implemented here yet, so each says so in its own words: a
# reader who presses "condense" learns that condensing needs a model, not that
# the endpoint is missing.
#
# **"This backend has no provider access" stopped being true above.** Asking and
# conversing now call a model when a key is configured, and these four are the
# ones that still have no implementation rather than no provider -- which is why
# their reasons say "not part of this backend yet" and not "there is no key".
# They are the obvious next piece of work.

NEEDS_MODEL_FOR_TURN = (
    "Adding a turn needs a language model to answer it, and this backend has "
    "none. The conversation and every turn already in it are fully readable and "
    "editable."
)
NEEDS_MODEL_TO_CONDENSE = (
    "Condensing the context needs a language model, which is not part of this "
    "backend yet. The full context is still there and still used; only the dense "
    "rewrite is unavailable."
)
NEEDS_MODEL_TO_SUMMARIZE = (
    "The caption and the summary are written by a language model, which is not "
    "part of this backend yet. Both fields can still be typed by hand and saved."
)

# --- the corpus study dialog's two buttons ----------------------------------
#
# Ask once, or start a conversation. Both take an operator graph the dialog
# composed and both answer from the library; they are the only routes in this
# backend that call a language model, and with no provider key configured they
# answer the same 501, with the same sentence, that they answered when they were
# in the list below. See study/views/corpus.py.

corpus = [
    path("ask/corpus/", views.AskCorpusView.as_view(), name="ask-corpus"),
    path(
        "converse/corpus/", views.ConverseCorpusView.as_view(), name="converse-corpus"
    ),
]

not_migrated = [
    # Continuing a conversation.
    path(
        "conversation/<int:conversation_id>/turns/",
        NotMigratedReasonView.as_view(reason=NEEDS_MODEL_FOR_TURN),
        name="conversation-turn-create",
    ),
    path(
        "conversation/<int:pk>/condense_context/",
        NotMigratedReasonView.as_view(reason=NEEDS_MODEL_TO_CONDENSE),
        name="conversation-condense-context",
    ),
    # The two "write me a caption for this turn" buttons.
    path(
        "conversation-turn/<int:pk>/summarize_user_text/",
        NotMigratedReasonView.as_view(reason=NEEDS_MODEL_TO_SUMMARIZE),
        name="conversation-turn-summarize-user",
    ),
    path(
        "conversation-turn/<int:pk>/summarize_assistant_text/",
        NotMigratedReasonView.as_view(reason=NEEDS_MODEL_TO_SUMMARIZE),
        name="conversation-turn-summarize-assistant",
    ),
]

urlpatterns = [
    # Before the router, so a specific path is never shadowed by a general one.
    *corpus,
    *not_migrated,
    *nested,
    path("", include(router.urls)),
    # Last.
    path("<path:unmatched>", NotMigratedView.as_view(), name="study-not-migrated"),
]

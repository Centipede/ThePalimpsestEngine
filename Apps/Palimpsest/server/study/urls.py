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
from vault.compat import NotMigratedView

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

# --- the routes that call a language model -----------------------------------
#
# Five of them now, and no 501 placeholders left: asking the corpus, starting a
# conversation from it, continuing one, condensing its context, and the two
# caption writers -- the last three as viewset actions, which is where the old
# server had them and what the router already knows how to address.
#
# **Where the reasons went.** Each of these used to be a `NotMigratedReasonView`
# with its sentence written here. The sentences still exist, in the views, and
# are still what a reader gets when this container has no provider key; they
# moved because a reason is now one branch of a real view rather than the whole
# of a route. See study/views/conversations.py and study/views/corpus.py.
#
# The ordering rule that mattered for those placeholders is now the router's
# problem rather than ours: DRF registers `conversation/<pk>/condense_context/`
# ahead of the detail route, so `condense_context` is never read as a lookup.

model_calling = [
    # The corpus study dialog's two buttons: ask once, or start a conversation.
    path("ask/corpus/", views.AskCorpusView.as_view(), name="ask-corpus"),
    path(
        "converse/corpus/", views.ConverseCorpusView.as_view(), name="converse-corpus"
    ),
    # Continuing a conversation. Spelled out rather than generated, like the
    # nested references above: it is a create under a parent, and four explicit
    # paths across this file cost less than a nested-router dependency.
    path(
        "conversation/<int:conversation_id>/turns/",
        views.ConversationTurnCreateView.as_view(),
        name="conversation-turn-create",
    ),
]

urlpatterns = [
    # Before the router, so a specific path is never shadowed by a general one.
    *model_calling,
    *nested,
    path("", include(router.urls)),
    # Last.
    path("<path:unmatched>", NotMigratedView.as_view(), name="study-not-migrated"),
]

"""
Every study viewset.

The shape of this layer, in one paragraph: each resource is a `ModelViewSet`
scoped in `get_queryset` to the requesting reader, so the scoping covers retrieve
and write as well as list; and nothing takes an owner from the request body.

**Two views here are not viewsets.** `AskCorpusView` and `ConverseCorpusView`
take an operator graph, evaluate it against the library and ask a language model
about what comes out; they are the first thing in this backend to need a provider
key, and with no key they answer the same 501 the routes answered before them.
The four operations that still need a model and have no implementation --
adding a turn, condensing a context, and the two caption writers -- remain in
urls.py as 501 routes with their own reasons, rather than as actions that cannot
work.
"""

from study.views.annotations import AnnotationPurposeViewSet
from study.views.corpus import AskCorpusView, ConverseCorpusView
from study.views.conversations import (
    ConversationRefViewSet,
    ConversationTurnViewSet,
    ConversationViewSet,
)
from study.views.notes import StudyNoteRefViewSet, StudyNoteViewSet
from study.views.questions import QuestionAnswerRefViewSet, QuestionAnswerViewSet

__all__ = [
    "AnnotationPurposeViewSet",
    "AskCorpusView",
    "ConverseCorpusView",
    "ConversationRefViewSet",
    "ConversationTurnViewSet",
    "ConversationViewSet",
    "StudyNoteRefViewSet",
    "StudyNoteViewSet",
    "QuestionAnswerRefViewSet",
    "QuestionAnswerViewSet",
]

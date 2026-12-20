"""
Every study viewset.

The shape of this layer, in one paragraph: each resource is a `ModelViewSet`
scoped in `get_queryset` to the requesting reader, so the scoping covers retrieve
and write as well as list; and nothing takes an owner from the request body.

**Three views here are not viewsets.** `AskCorpusView` and `ConverseCorpusView`
take an operator graph, evaluate it against the library and ask a language model
about what comes out; `ConversationTurnCreateView` continues a conversation
already started that way. Condensing a context and the two caption writers are
actions on the viewsets they belong to.

Those five are every model call in this backend, and **none of them is a 501
placeholder any more**. What each still does with no provider key configured is
answer 501 with its own sentence, which is the same news a reader got before --
the difference is that it is now one branch of a working view.
"""

from study.views.annotations import AnnotationPurposeViewSet
from study.views.corpus import AskCorpusView, ConverseCorpusView
from study.views.conversations import (
    ConversationRefViewSet,
    ConversationTurnCreateView,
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
    "ConversationTurnCreateView",
    "ConversationTurnViewSet",
    "ConversationViewSet",
    "StudyNoteRefViewSet",
    "StudyNoteViewSet",
    "QuestionAnswerRefViewSet",
    "QuestionAnswerViewSet",
]

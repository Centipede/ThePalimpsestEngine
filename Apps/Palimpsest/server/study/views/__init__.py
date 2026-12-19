"""
Every study viewset.

The shape of this layer, in one paragraph: each resource is a `ModelViewSet`
scoped in `get_queryset` to the requesting reader, so the scoping covers retrieve
and write as well as list; nothing takes an owner from the request body; and
every operation that would need a language model lives in urls.py as a 501 with
its own reason rather than as an action that cannot work.
"""

from study.views.annotations import AnnotationPurposeViewSet
from study.views.conversations import (
    ConversationRefViewSet,
    ConversationTurnViewSet,
    ConversationViewSet,
)
from study.views.notes import StudyNoteRefViewSet, StudyNoteViewSet
from study.views.questions import QuestionAnswerRefViewSet, QuestionAnswerViewSet

__all__ = [
    "AnnotationPurposeViewSet",
    "ConversationRefViewSet",
    "ConversationTurnViewSet",
    "ConversationViewSet",
    "StudyNoteRefViewSet",
    "StudyNoteViewSet",
    "QuestionAnswerRefViewSet",
    "QuestionAnswerViewSet",
]

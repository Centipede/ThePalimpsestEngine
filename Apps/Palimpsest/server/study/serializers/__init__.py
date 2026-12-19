"""
The study payloads.

Two rules hold across every serializer here, and both come from
Documentation/Planning/BackendMigration.md section 4:

  * **Explicit `fields = [...]`, never `'__all__'`.** The old app used `'__all__'`
    everywhere, and that is how its payloads grew keys nobody asked for and how
    dropping a model became a frontend-visible event. The key sets here are the
    same ones the old server produced -- the difference is that they are now
    written down.

  * **The payload contract is the old server's.** The Vue app is in production use
    and was not changed for this backend, so a key that was null stays null and a
    key that was absent stays absent.

The one shared piece of behaviour -- reconciling a submitted `references` list
against the stored one -- lives in references.py rather than being written out
three times.
"""

from study.serializers.annotations import AnnotationPurposeSerializer
from study.serializers.conversations import (
    ConversationRefSerializer,
    ConversationSerializer,
    ConversationTurnSerializer,
)
from study.serializers.notes import StudyNoteRefSerializer, StudyNoteSerializer
from study.serializers.queries import OptionalQueryMixin
from study.serializers.questions import (
    QuestionAnswerRefSerializer,
    QuestionAnswerSerializer,
)
from study.serializers.references import (
    LibraryReferenceSerializer,
    NestedReferencesMixin,
)

__all__ = [
    "AnnotationPurposeSerializer",
    "ConversationRefSerializer",
    "ConversationSerializer",
    "ConversationTurnSerializer",
    "LibraryReferenceSerializer",
    "NestedReferencesMixin",
    "OptionalQueryMixin",
    "StudyNoteRefSerializer",
    "StudyNoteSerializer",
    "QuestionAnswerRefSerializer",
    "QuestionAnswerSerializer",
]

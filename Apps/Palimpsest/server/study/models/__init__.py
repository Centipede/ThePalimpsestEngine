"""
The study side's models, and the rules that govern all of them.

**The table names are the old app's.** Every model here sets `db_table` to
`teststudy_*`, for exactly the reason `vault` sets `testbooks_*`: the same code
serves a fresh empty database and the OLD PRODUCTION database, which the old
Django still owns. Clean Python names, legacy table names. The rename to
`study_*` is one `AlterModelTable` per model, written only once the old Django is
switched off for good -- see Documentation/Planning/BackendMigration.md section 2.

Three rules carried over, and one broken on purpose:

  * **Every reference into the library is nullable and SET_NULL.** Deleting a
    book, a page, a section or a block never destroys the reader's notes about
    it; the row survives with its foreign key emptied and its text coordinate
    intact. study/models/references.py says more.

  * **The user is referenced through `settings.AUTH_USER_MODEL`**, the string --
    never `get_user_model()` at import time, never a direct import of the
    concrete model. Views, serializers, commands and tests use
    `get_user_model()`.

  * **The field definitions were derived from the old app's migration end state,
    not from its models.py.** That source file has drifted from its own database
    before, so the database is the authority. `manage.py vault_schema_check`
    covers this app too and is the thing to run after touching a field here.

  * **Broken deliberately: the dependency arrow points one way.** `study` may
    depend on `vault`; `vault` must never import `study` at module level. The old
    `testbooks.SearchBlock` carried `of_qa`, a foreign key INTO `teststudy`, and
    that made the two apps mutually dependent at the schema level. That column is
    still not carried -- see vault/compat.py -- and the three places where
    `vault` genuinely needs a study row reach it through a function-local import,
    as the old server did.

### What is NOT here, and why

Seven of the old app's fifteen models are absent. None of them is an oversight,
and none of their tables is touched: in shared mode this backend issues no DDL
at all (the `migrate` override refuses), so every row in them survives untouched
and unread. They are simply not described from here.

  PenAnnotation
      Anchored a highlight to a range of hOCR word ids, which do not survive a
      re-OCR -- the anchor is unmaintainable by construction. The replacement
      will key on the quoted text instead. The palette, `AnnotationPurpose`,
      stays. See study/models/annotations.py.

  NoteSearchHitSimple
      A saved search hit attached to a note. Unlikely to survive in this shape,
      and its `in_part` pointed at `testbooks.ContentPart`, which `vault` does
      not carry either.

  QAQuiz, QAQuizMultipleChoiceTest
      Self-test material generated from a QuestionAnswer. Needs a language model
      to be worth anything, and had no API even on the old server.

  BackgroundQueryAgent, BQAAttachedAgent, BackgroundQueryJob
      Per-section agent jobs. Needs the background worker, had no API either, and
      `BackgroundQueryAgent.action` pointed at `testbooks.ScriptAction`, which
      `vault` does not carry.

`vault_schema_check` will list those seven tables under "in the database, in no
model". That list is the record of this decision; check it against this docstring
rather than treating a name on it as a bug.
"""

from study.models.annotations import AnnotationPurpose
from study.models.conversations import (
    Conversation,
    ConversationRef,
    ConversationTurn,
)
from study.models.notes import StudyNote, StudyNoteRef
from study.models.questions import QuestionAnswer, QuestionAnswerRef
from study.models.references import LibraryReference

__all__ = [
    # the shared half of the three reference models
    "LibraryReference",
    # notes
    "StudyNote",
    "StudyNoteRef",
    # annotations
    "AnnotationPurpose",
    # conversations
    "Conversation",
    "ConversationTurn",
    "ConversationRef",
    # questions and answers
    "QuestionAnswer",
    "QuestionAnswerRef",
]

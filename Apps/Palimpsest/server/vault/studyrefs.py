"""
The one place the library reaches into the study side.

A book payload and a section payload each carry three keys -- `question_answers`,
`conversations`, `studynotes` -- listing the reader's own material attached to
that book or that section. They are what puts a badge on a chapter in the table
of contents.

**This is the whole of the `vault` -> `study` traffic, and it is deliberately
narrow.** The dependency arrow points from `study` to `vault`: study models have
foreign keys into the library, the library has none into study, and no module
under `vault/` imports `study` at import time. The import here happens inside the
call, exactly as the old server did it, so the apps load in either order and
`vault` keeps describing a library that knows nothing about readers.

Two functions, and the first is what makes the second affordable:

  * `study_prefetches()` builds the `Prefetch` objects a view attaches -- one
    query per kind for the whole response, rather than one per section;
  * `study_references()` reads what that parked, and falls back to its own query
    when a view set the flags without prefetching.

A book of three hundred sections is three hundred queries down that fallback, so
if these keys ever appear on a new endpoint the prefetch goes with them. The
query-count tests are what hold that line.

The null/list distinction is the old contract and is load-bearing: the key is
`null` when the caller did not ask, a list when it did, and `[]` for a caller who
asked without being authenticated. The frontend reads null or missing as "no
badge".
"""

from dataclasses import dataclass
from typing import Callable

from django.db.models import Prefetch


@dataclass(frozen=True)
class _Kind:
    """One of the three reference kinds, and everything that differs about it."""

    #: The query parameter, and the context flag the view copies it into.
    flag: str
    #: The reverse accessor -- the same name on Book and on LSSection.
    relation: str
    #: Where a prefetch parks the rows.
    attr: str
    #: The foreign key from the reference back to the thing the reader owns.
    owner_path: str
    #: Returns (serializer_class, manager, extra_filters). A function, so that
    #: `study` is imported when this is called and never when vault is loaded.
    load: Callable


def _questions_answers():
    from study.models import QuestionAnswerRef
    from study.serializers import QuestionAnswerRefSerializer

    # Canned material is the library's own supplied questions, not the reader's,
    # and the reading screens have never counted it as theirs.
    return (
        QuestionAnswerRefSerializer,
        QuestionAnswerRef.objects,
        {"of_questionanswer__is_canned": False},
    )


def _conversations():
    from study.models import Conversation, ConversationRef
    from study.serializers import ConversationRefSerializer

    # Only talk-with-book conversations are attached to the library; a plain chat
    # or a self-test is not about a particular chapter.
    return (
        ConversationRefSerializer,
        ConversationRef.objects,
        {"of_conversation__goal": Conversation.Goal.TALK_WITH_BOOK},
    )


def _studynotes():
    from study.models import StudyNoteRef
    from study.serializers import StudyNoteRefSerializer

    return StudyNoteRefSerializer, StudyNoteRef.objects, {}


KINDS = {
    "qas": _Kind(
        flag="qas",
        relation="questions_answers",
        attr="prefetched_qas",
        owner_path="of_questionanswer",
        load=_questions_answers,
    ),
    "conversations": _Kind(
        flag="conversations",
        relation="conversations",
        attr="prefetched_conversations",
        owner_path="of_conversation",
        load=_conversations,
    ),
    "studynotes": _Kind(
        flag="studynotes",
        relation="studynotes",
        attr="prefetched_studynotes",
        owner_path="of_studynote",
        load=_studynotes,
    ),
}


def _reader(context):
    """The authenticated reader, or None."""
    user = getattr(context.get("request"), "user", None)
    if user is None or not user.is_authenticated:
        return None
    return user


def _mine(kind, user, extra_filters):
    """The filter naming this reader's references of one kind."""
    return {f"{kind.owner_path}__owned_by": user, **extra_filters}


def study_prefetches(context):
    """
    The Prefetch objects for whichever reference kinds the caller asked for.

    Apply the same list to the book queryset and to the section queryset: the
    three reverse accessors are named identically on both.

    Empty when nothing was asked for, and empty when there is no authenticated
    reader -- then there is nothing of theirs to fetch, and the serializer
    answers [] without touching the database.
    """
    user = _reader(context)
    if user is None:
        return []

    prefetches = []
    for kind in KINDS.values():
        if not context.get(kind.flag):
            continue
        serializer_class, manager, extra_filters = kind.load()
        queryset = manager.filter(**_mine(kind, user, extra_filters))
        if context.get("ref_title"):
            # get_title crosses to the parent for its title. Without this that
            # is one query per reference, which is worse than the one this
            # prefetch saved.
            queryset = queryset.select_related(kind.owner_path)
        prefetches.append(Prefetch(kind.relation, queryset=queryset, to_attr=kind.attr))
    return prefetches


def study_references(obj, context, kind_name):
    """One of the three keys, for one book or one section."""
    kind = KINDS[kind_name]
    if not context.get(kind.flag):
        return None

    serializer_class, _, extra_filters = kind.load()

    prefetched = getattr(obj, kind.attr, None)
    if prefetched is not None:
        return serializer_class(prefetched, many=True, context=context).data

    user = _reader(context)
    if user is None:
        return []

    # Correct, and one query per object. See the module docstring.
    rows = getattr(obj, kind.relation).filter(**_mine(kind, user, extra_filters))
    return serializer_class(rows, many=True, context=context).data

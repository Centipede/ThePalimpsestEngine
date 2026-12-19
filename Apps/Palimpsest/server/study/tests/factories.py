"""
Builders for a reader's own material.

These sit on top of `vault.tests.factories`: a study row is only interesting
where it points at a book, so most builders take a section or a book and fill in
both halves of the pointer -- the foreign key and the text coordinate. Filling
only one is the bug these are meant to make hard, because a reference with a
foreign key and no `in_section_pf` survives nothing, and one with a coordinate and
no key is invisible to a join.

Everything takes keyword overrides and nothing reads global state.
"""

from study.models import (
    AnnotationPurpose,
    Conversation,
    ConversationRef,
    ConversationTurn,
    QuestionAnswer,
    QuestionAnswerRef,
    StudyNote,
    StudyNoteRef,
)


def reference_coordinates(*, book=None, section=None, content=None, page=None):
    """
    The five-part pointer, with the text coordinate derived from the objects.

    One helper for all three reference kinds, because getting the pairing right
    is the only thing that matters and it is identical every time.
    """
    if section is not None and book is None:
        book = section.of_book
    if content is not None and section is None:
        section = content.of_section

    return {
        "in_book": book,
        "in_book_mn": book.machine_name if book else None,
        "in_section": section,
        "in_section_pf": str(section.path_full) if section else None,
        "in_block": content,
        "in_block_pi": content.path_id if content else None,
        "on_page": page,
    }


def make_note(owner, *, title="On the harbour", content_md="Some thoughts.", **kwargs):
    return StudyNote.objects.create(
        owned_by=owner, title=title, content_md=content_md, **kwargs
    )


def make_note_ref(note, *, book=None, section=None, content=None, page=None, **kwargs):
    return StudyNoteRef.objects.create(
        of_studynote=note,
        **reference_coordinates(
            book=book, section=section, content=content, page=page
        ),
        **kwargs,
    )


def make_question_answer(
    owner,
    *,
    title="Who is Mr Hyde?",
    question="Who is Mr Hyde?",
    answer="A man with a leather case.",
    **kwargs,
):
    return QuestionAnswer.objects.create(
        owned_by=owner, title=title, question=question, answer=answer, **kwargs
    )


def make_question_answer_ref(
    qa, *, book=None, section=None, content=None, page=None, **kwargs
):
    return QuestionAnswerRef.objects.create(
        of_questionanswer=qa,
        **reference_coordinates(
            book=book, section=section, content=content, page=page
        ),
        **kwargs,
    )


def make_conversation(
    owner,
    *,
    title="About the harbour",
    context_full="Four paragraphs of placeholder prose.",
    goal=Conversation.Goal.TALK_WITH_BOOK,
    **kwargs,
):
    """
    Defaults to TALK_WITH_BOOK, which is the goal the library reports.

    `vault/studyrefs.py` only counts talk-with-book conversations against a book
    or a section, so a fixture built with the model default (CHAT) would be
    invisible there -- and a test that expected to see it would look broken for
    the wrong reason.
    """
    return Conversation.objects.create(
        owned_by=owner,
        title=title,
        context_full=context_full,
        goal=goal,
        **kwargs,
    )


def make_conversation_ref(
    conversation, *, book=None, section=None, content=None, page=None, **kwargs
):
    return ConversationRef.objects.create(
        of_conversation=conversation,
        **reference_coordinates(
            book=book, section=section, content=content, page=page
        ),
        **kwargs,
    )


def make_turn(
    conversation,
    *,
    question="Why was the harbour quiet?",
    answer="No one could say.",
    **kwargs,
):
    return ConversationTurn.objects.create(
        of_conversation=conversation, question=question, answer=answer, **kwargs
    )


def make_annotation_purpose(*, name="Important", color="#FFDD00", **kwargs):
    return AnnotationPurpose.objects.create(name=name, color=color, **kwargs)

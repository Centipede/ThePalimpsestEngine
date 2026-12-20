"""
Talking with a book: a conversation, its turns, and where it points.

A conversation carries the material it was started from (`context_full`, and a
condensed `context_dense`) so that later turns can be answered without searching
the corpus again. `query_latest` and `ConversationTurn.query` hold the operator
graph that found that material -- see Documentation/Planning/GraphMethodology.md;
they are stored as JSON and validated only when something evaluates them.
"""

from django.conf import settings
from django.db import models

from study.models.references import LibraryReference


class Conversation(models.Model):
    """
    One conversation, owned by one reader.

    **A conversation is started and continued by calling a language model.**
    `study/views/corpus.py` writes this row, its first turn and its references
    from a graph the reading UI composed; `study/views/conversations.py` adds
    every turn after that, replaying the whole conversation each time. With no
    provider key configured both answer 501, and the rows stay fully readable
    and editable either way.

    `context_full` is the material the conversation was started from and is never
    rewritten. `context_dense` is the condensed form, written on request, and the
    one that is actually sent once it exists -- which is the point of condensing.
    """

    class Goal(models.TextChoices):
        CHAT = "C", "Chat"
        SELF_TEST = "ST", "Self Test"
        TALK_WITH_BOOK = "TWB", "Talk with Book"

    owned_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="my_conversations",
    )

    title = models.CharField(max_length=200, null=True, blank=True)

    # NOT NULL in production, and no default. A conversation without the
    # material it was started from cannot be continued.
    context_full = models.TextField()
    context_dense = models.TextField(null=True, blank=True)

    goal = models.CharField(max_length=3, choices=Goal.choices, default=Goal.CHAT)

    system_prompt = models.TextField(null=True, blank=True)
    model = models.CharField(max_length=100, null=True, blank=True)

    query_latest = models.JSONField(
        blank=True,
        default=dict,
        help_text="The most recent query that was run in some of the turns.",
    )

    conversation_history = models.JSONField(blank=True, default=dict)
    metadata = models.JSONField(blank=True, default=dict)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "teststudy_conversation"

    def __str__(self):
        return self.title or f"Conversation {self.pk}"


class ConversationTurn(models.Model):
    """
    One question and its answer.

    The four `*_note` / `*_summary` fields are the condensed forms a reader sees
    in a folded turn: `note` is a one-line caption, `summary` a dense restatement
    that resolves what the turn was referring to. The old server generated both
    with a model; here they are editable text, and PATCHing a note is what the
    Vue app actually does with this endpoint.
    """

    of_conversation = models.ForeignKey(
        Conversation, on_delete=models.CASCADE, related_name="turns"
    )

    system_prompt = models.TextField(null=True, blank=True)
    model = models.CharField(max_length=100, null=True, blank=True)

    query = models.JSONField(
        blank=True,
        default=dict,
        help_text=(
            "Some OperatorNode that describes what the user did in the UI to "
            "find material"
        ),
    )

    question = models.TextField()
    question_note = models.CharField(max_length=200, null=True, blank=True)
    question_summary = models.TextField(null=True, blank=True)
    answer = models.TextField()
    answer_note = models.CharField(max_length=200, null=True, blank=True)
    answer_summary = models.TextField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "teststudy_conversationturn"
        # Chronological, and `id` as the tiebreak because two turns written in
        # the same transaction can share a timestamp.
        ordering = ["created_at", "id"]

    def __str__(self):
        return f"Turn {self.pk} of conversation {self.of_conversation_id}"


class ConversationRef(LibraryReference):
    """Where a conversation points. See study/models/references.py."""

    of_conversation = models.ForeignKey(
        Conversation, on_delete=models.CASCADE, related_name="references"
    )

    in_book = models.ForeignKey(
        "vault.Book",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="conversations",
    )
    on_page = models.ForeignKey(
        "vault.Page",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="conversations",
    )
    in_section = models.ForeignKey(
        "vault.LSSection",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="conversations",
    )
    in_block = models.ForeignKey(
        "vault.LSContent",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="conversations",
    )

    class Meta(LibraryReference.Meta):
        db_table = "teststudy_conversationref"

    def __str__(self):
        return f"Conversation ref {self.id} -> {self.in_book_mn}/{self.in_section_pf}"

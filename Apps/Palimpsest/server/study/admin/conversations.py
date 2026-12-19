"""Conversations and their turns."""

from django.contrib import admin

from study.models import Conversation, ConversationRef, ConversationTurn


class ConversationRefInline(admin.TabularInline):
    model = ConversationRef
    extra = 0
    raw_id_fields = ["in_book", "on_page", "in_section", "in_block"]


class ConversationTurnInline(admin.StackedInline):
    """
    The turns, read-only.

    Stacked rather than tabular because a turn is two long texts, and read-only
    because an answer is a record of what was said: editing it here would make
    the transcript a draft. The captions are editable where a reader edits them,
    through the API.
    """

    model = ConversationTurn
    extra = 0
    can_delete = False
    fields = ["created_at", "question", "question_note", "answer", "answer_note"]
    readonly_fields = fields

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(Conversation)
class ConversationAdmin(admin.ModelAdmin):
    list_display = ["id", "title", "goal", "owned_by", "model", "updated_at"]
    list_filter = ["goal", "owned_by"]
    search_fields = ["title", "context_full"]
    list_select_related = ["owned_by"]
    ordering = ["-updated_at"]
    inlines = [ConversationRefInline, ConversationTurnInline]


@admin.register(ConversationTurn)
class ConversationTurnAdmin(admin.ModelAdmin):
    """
    Registered on its own as well as inline, so a turn can be found by what it
    says rather than only by the conversation it belongs to.
    """

    list_display = ["id", "of_conversation", "question_note", "created_at"]
    search_fields = ["question", "answer", "question_note", "answer_note"]
    raw_id_fields = ["of_conversation"]
    ordering = ["-created_at"]

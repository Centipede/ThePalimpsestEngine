"""Questions and answers."""

from django.contrib import admin

from study.models import QuestionAnswer, QuestionAnswerRef


class QuestionAnswerRefInline(admin.TabularInline):
    model = QuestionAnswerRef
    extra = 0
    raw_id_fields = ["in_book", "on_page", "in_section", "in_block"]


@admin.register(QuestionAnswer)
class QuestionAnswerAdmin(admin.ModelAdmin):
    list_display = ["id", "title", "owned_by", "of_studynote", "is_canned"]
    list_filter = ["is_canned", "owned_by"]
    search_fields = ["title", "question", "answer"]
    list_select_related = ["owned_by", "of_studynote"]
    raw_id_fields = ["of_studynote"]
    ordering = ["-id"]
    inlines = [QuestionAnswerRefInline]

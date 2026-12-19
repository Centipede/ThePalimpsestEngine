"""The highlighter palette."""

from django.contrib import admin

from study.models import AnnotationPurpose


@admin.register(AnnotationPurpose)
class AnnotationPurposeAdmin(admin.ModelAdmin):
    list_display = ["id", "order_key", "name", "purpose", "tooltype", "color"]
    list_filter = ["purpose", "tooltype"]
    ordering = ["order_key"]

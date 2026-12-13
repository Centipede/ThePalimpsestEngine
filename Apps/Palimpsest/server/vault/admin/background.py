"""
Background tasks and their jobs.

Nothing in this backend runs them; see vault/models/background.py.
"""

from django.contrib import admin

from vault.models import (
    BackgroundJob,
    BackgroundTask,
)


class BackgroundJobInline(admin.TabularInline):
    """
    A task's jobs, read-only.

    Read-only because a job's two JSON columns are cursors a running worker
    advances, and hand-editing one is how you get a job that reports work done
    that was never done. Nothing in THIS backend runs them -- but the rows are
    shared with a server that does.
    """

    model = BackgroundJob
    extra = 0
    can_delete = False
    fields = [
        "in_section",
        "gather_info_status",
        "match_identity_status",
        "started_at",
        "stopped_at",
        "finished_at",
    ]
    readonly_fields = fields
    raw_id_fields = ["in_section"]

    def has_add_permission(self, request, obj):
        return False

    def has_change_permission(self, request, obj=None):
        # readonly_fields above already makes every field unwritable, so this is
        # belt and braces -- but it is the honest declaration, and it is what a
        # reader checks rather than having to reason about the field list.
        return False


@admin.register(BackgroundTask)
class BackgroundTaskAdmin(admin.ModelAdmin):
    list_display = ["id", "goal", "title", "in_book", "for_identity", "last_sliced_at"]
    list_filter = ["goal"]
    list_select_related = ["in_book", "for_identity"]
    raw_id_fields = ["in_book", "for_identity"]
    inlines = [BackgroundJobInline]

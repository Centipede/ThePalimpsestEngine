"""
Background work records: a task and its jobs.

Read-only here, and read-only in fact -- nothing in this backend runs a job. The
section info pane polls `active_background_task` to follow work the old server's
worker started, which is why these are migrated at all: with the worker absent
the pane shows "nothing running", and that is the truth.
"""

from rest_framework import serializers

from vault.models import BackgroundJob, BackgroundTask


class BackgroundJobSerializer(serializers.ModelSerializer):
    # The section as its path, not its pk: the pane labels the job with the
    # section a reader can navigate to, and path_full is the address.
    in_section = serializers.CharField(
        source="in_section.path_full", read_only=True, allow_null=True
    )

    class Meta:
        model = BackgroundJob
        fields = [
            "id",
            "in_section",
            "started_at",
            "stopped_at",
            # Beside stopped_at because it is the only thing that gives that
            # timestamp a meaning: stopping is what releasing a slice does, so a
            # job between slices and a job the runner has given up on are the
            # same pair of timestamps. Null on both of the old worker's rows and
            # on every ordinary release; the slug is sent as it is, and the pane
            # is what says it in words.
            "stopped_reason",
            "finished_at",
            "gather_info_status",
        ]


class BackgroundTaskSerializer(serializers.ModelSerializer):
    jobs = BackgroundJobSerializer(many=True, read_only=True)

    class Meta:
        model = BackgroundTask
        fields = ["id", "goal", "title", "language_target", "jobs"]

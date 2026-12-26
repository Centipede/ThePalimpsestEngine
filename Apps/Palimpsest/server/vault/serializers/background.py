"""
Background work records: a task and its jobs.

Read-only here. The section info pane polls `active_background_task` to follow
what the runner is doing in a section -- which, since December 2026, is a real
answer rather than the "nothing running" that was true while there was no runner.

**Both goals have to read well here**, and they are shaped differently. A
gather-info task's progress is in its jobs, one per section, each with a phase
and a cursor; an identity scan's progress is in the *task*, because its triage
batches span several of its jobs. So the task carries `match_identity` and the
job carries `match_identity_status`, and a pane that shows one goal's fields for
the other shows empty boxes.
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
            # Sent for both goals, and empty for the one it is not about. For an
            # identity scan this is the per-section cursor -- the contexts in
            # this section still owed an answer -- and it is the only per-job
            # progress a scan has.
            "match_identity_status",
        ]


class BackgroundTaskSerializer(serializers.ModelSerializer):
    jobs = BackgroundJobSerializer(many=True, read_only=True)

    # Which gather-info phases the runner can actually walk, so the pane can say
    # "queued, and nothing will pick this up yet" instead of showing eight jobs
    # that never start and offering no reason. Sent as a list on every task,
    # because it is a fact about the server and not about this task; empty while
    # step 5 of the migration is unbuilt, which is the honest answer today.
    implemented_phases = serializers.SerializerMethodField()

    def get_implemented_phases(self, task):
        # Imported in the method: vault.runner is the runner's tenant side and
        # has no business being imported when a serializer module is loaded.
        from vault.runner.gather import IMPLEMENTED_PHASES

        return sorted(IMPLEMENTED_PHASES)

    # The identity being scanned, by name, for the pane's heading: a scan has no
    # title, and "match-identity" over a list of chapter rows says nothing about
    # which person is being looked for.
    identity_name = serializers.CharField(
        source="for_identity.name", read_only=True, allow_null=True
    )

    class Meta:
        model = BackgroundTask
        fields = [
            "id",
            "goal",
            "title",
            "language_target",
            "identity_name",
            # The scan's own state: phase, note, frontier. `phase` is
            # 'build_dossier', 'scanning' or 'dormant', and the note is what the
            # runner wants a person to read -- why it parked, or that it has
            # looked everywhere within reach. Empty for a gather-info task.
            "match_identity",
            # When the runner last took a slice of this task. For a scan it is
            # the whole of "is anything happening", since a scan's jobs are not
            # gripped one at a time the way a gather-info job is.
            "last_sliced_at",
            "implemented_phases",
            "jobs",
        ]

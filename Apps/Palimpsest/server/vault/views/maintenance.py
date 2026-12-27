"""
The staff maintenance endpoints for one section.

Five of them. Three are read-only or pure database work:

  * `active_background_task` -- what the worker is doing. Nothing here runs a
    worker, so it reports whatever the old server last left behind, which is the
    truth.
  * `essentials_pyramid_status` -- what the pyramid has done and what is left.
    The whole point of this endpoint is that it makes no model call, so it is
    safe to open a panel on; every step it reports as remaining is one paid call
    that something else would have to make.
  * `remove_records` -- the destructive one, and pure Postgres.

And two start background work, which since the runner exists means writing rows
and returning:

  * `start_gather_info` -- turns the posted options into a task with its phases
    and fans out one job per section in the subtree.
  * `start_essentials_pyramid` -- the same machinery with the three essentials
    the pyramid needs, plus the walk's report so the caller sees the size of what
    it just asked for.

Neither makes a model call, and neither waits: the runner picks the rows up
within one idle period. What they queue IS a run of model calls, so a backend
with no provider key writes rows that the runner will fail to act on -- which is
the honest state of this repository and is visible in the info pane rather than
hidden behind a refusal here.
"""

from django.db.models import F
from django.db.models.functions import Coalesce
from django.shortcuts import get_object_or_404
from rest_framework.permissions import IsAdminUser
from rest_framework.response import Response
from rest_framework.views import APIView

from vault.models import (
    BackgroundJob,
    Book,
    ContentInfoRecord,
    EssentialDigest,
    EssentialOutline,
    FacetQuery,
    FindingContext,
    FindingOccurrence,
    LSContent,
    LSSection,
    SectionInfoRecord,
)
from vault.models.background import BackgroundTask
from vault.serializers import BackgroundTaskSerializer
from vault.tools.essentials import ABSORBED, invalidate_absorbed_ancestors
from vault.tools.manifests import remove_from_manifest, remove_from_manifest_batch
from vault.tools.pyramid import PyramidWalk
from vault.tools.scheduling import create_gather_info_task


def _section_of(bookmn, secpf):
    book = get_object_or_404(Book, machine_name=bookmn)
    return get_object_or_404(LSSection, of_book=book, path_full=secpf)


class SectionActiveBackgroundTaskView(APIView):
    permission_classes = [IsAdminUser]

    def get(self, request, bookmn, secpf):
        section = _section_of(bookmn, secpf)

        # Unfinished first, then the most recently started -- **nulls last**,
        # which the old ordering got wrong the moment a second goal existed.
        # `-started_at` puts NULLs first in Postgres, and an identity scan's jobs
        # are never started individually (a triage batch spans several of them),
        # so a scan enqueued over a book would have hidden the gather-info run
        # actually working in this section.
        job = (
            BackgroundJob.objects.filter(in_section=section)
            .select_related("of_task", "of_task__for_identity")
            .order_by(
                F("finished_at").asc(nulls_first=True),
                F("started_at").desc(nulls_last=True),
                "-pk",
            )
            .first()
        )
        if job is None:
            # null, not {}: the pane reads "no task" from a null body.
            return Response(None)

        return Response(
            BackgroundTaskSerializer(job.of_task, context={"request": request}).data
        )


class SectionEssentialsPyramidStatusView(APIView):
    """
    GET -> {"root", "book", "totals": {...}, "next_step", "sections": [...]}

    Per section: whether it has text of its own, how many subsections it has,
    whether its own representation and its absorbed one are in place, and whether
    its digest is a legacy one that a run would write again.
    """

    permission_classes = [IsAdminUser]

    def get(self, request, bookmn, secpf):
        section = _section_of(bookmn, secpf)
        force = bool(request.query_params.get("force"))
        return Response(PyramidWalk.for_root(section, force=force).report())


def _needs_from(payload):
    """
    A `GINeeds` from what the tools panel posted.

    Every level defaults to empty, so a body that names only one level asks for
    only that level. `for_segments` is always empty: segments are an overlay for
    reading, and nothing gathers against them.
    """
    section_req = payload.get("section", {})
    contexts_req = payload.get("contexts", {})
    content_req = payload.get("content", {})

    return BackgroundTask.GINeeds(
        # 'absorbed' in section.essentials is what asks for the pyramid rather
        # than the plain context-free section digest. See plan_gather_info_phases.
        for_sections=BackgroundTask.GIOrderList(
            essentials=section_req.get("essentials", []),
            facets=section_req.get("facets", []),
        ),
        # The grouping level on its own: cluster what the blocks already hold,
        # without re-running the block-level facet queries.
        for_contexts=BackgroundTask.GIContextList(
            facets=contexts_req.get("facets", [])
        ),
        for_content=BackgroundTask.GIOrderList(
            essentials=content_req.get("essentials", []),
            facets=content_req.get("facets", []),
        ),
        for_segments=BackgroundTask.GIOrderList(essentials=[], facets=[]),
    )


class SectionStartGatherInfoView(APIView):
    """
    POST /book/<mn>/section/<pf>/maintenance/job/start_gather_info

    Body: {"section": {...}, "contexts": {...}, "content": {...}, "force": false},
    which is exactly what `GatherOptions` in the Vue app sends.

    Returns {"status": "success", "task_id": n} once the rows are written. The
    frontend reads nothing from the body -- it follows the work through
    `active_background_task/` -- but the task id is what makes a log line or a
    bug report possible.
    """

    permission_classes = [IsAdminUser]

    def post(self, request, bookmn, secpf):
        section = _section_of(bookmn, secpf)
        needs = _needs_from(request.data)
        task, error = create_gather_info_task(
            section, needs, force=bool(request.data.get("force", False))
        )
        if error:
            # 400 and not 500: "you asked for nothing" is a statement about the
            # body, and the panel can put it in front of the person who pressed.
            return Response({"status": "error", "message": error}, status=400)
        return Response({"status": "success", "task_id": task.id})


class SectionStartEssentialsPyramidView(APIView):
    """
    POST /book/<mn>/section/<pf>/maintenance/job/start_essentials_pyramid

    Body: {"force": false, "outline": true}

    The same machinery as start_gather_info with section.essentials =
    ['digest', 'outline', 'absorbed'], which is the combination the pyramid
    needs. It exists as its own endpoint because that is the whole of what anyone
    wants when they ask for the pyramid, and because asking for it by listing
    three essentials invites listing two of them.

    Nothing is deleted first. A section whose digest predates the pyramid is
    recognised by having no own summary and is written again; one already done is
    skipped. So the same call can be made twice, or interrupted and made again,
    and only does what is still owed -- which is what `force` is for when that is
    not what you want.
    """

    permission_classes = [IsAdminUser]

    def post(self, request, bookmn, secpf):
        section = _section_of(bookmn, secpf)
        force = bool(request.data.get("force", False))

        essentials = ["digest", ABSORBED]
        if request.data.get("outline", True):
            essentials.insert(1, "outline")

        needs = BackgroundTask.GINeeds(
            for_sections=BackgroundTask.GIOrderList(
                essentials=essentials, facets=[]
            ),
            for_contexts=BackgroundTask.GIContextList(facets=[]),
            for_content=BackgroundTask.GIOrderList(essentials=[], facets=[]),
            for_segments=BackgroundTask.GIOrderList(essentials=[], facets=[]),
        )

        task, error = create_gather_info_task(section, needs, force=force)
        if error:
            return Response({"status": "error", "message": error}, status=400)

        # The same report the status endpoint gives, so that the panel can say
        # how many steps were just queued without a second round trip.
        report = PyramidWalk.for_root(
            section, force=force, needs=essentials
        ).report()
        return Response(
            {
                "status": "success",
                "task_id": task.id,
                "totals": report["totals"],
                "next_step": report["next_step"],
            }
        )


class SectionRemoveRecordsView(APIView):
    """
    POST /book/<mn>/section/<pf>/maintenance/remove_records

    Throws away generated records for a section **and all of its descendants**,
    so that they can be generated again. Pure database work: no model is asked
    anything, which is why this one is here in full while the generate buttons
    are not.

    The body names three levels, and the middle one is the reason the endpoint is
    shaped this way:

        {"section":  {"essentials": [...], "facets": [...]},
         "contexts": {"facets": [...], "include_identified": false},
         "content":  {"essentials": [...], "facets": [...]}}

    `contexts` is the groupings of block findings and nothing else. Dropping
    those lets a grouping be rebuilt without re-running the extraction that
    produced the findings -- which is the expensive half. Removing a `content`
    facet still takes its groupings with it, since findings with nothing left to
    group cannot keep a grouping.

    Three count maps come back, and the second two are what make the result
    honest: `deleted_counts` is what went, `restored_counts` is what was put
    back rather than deleted, and `preserved_counts` is what a rule kept -- so a
    caller who asked to reset a grouping and finds it still there need not go
    looking for a bug.
    """

    permission_classes = [IsAdminUser]

    # Counted per model rather than from the first element of delete()'s return,
    # which is the grand total including every cascaded row -- and made the
    # response read as if far more had been removed than was asked for.
    COUNTED = {
        "vault.EssentialDigest": "essential_digests",
        "vault.EssentialOutline": "essential_outlines",
        "vault.SectionInfoRecord": "section_info_records",
        "vault.ContentInfoRecord": "content_info_records",
        "vault.FindingContext": "finding_contexts",
        "vault.FindingOccurrence": "finding_occurrences",
        # Cascaded from FindingContext rather than asked for, but a
        # grouping-only removal makes these the main collateral, so they are no
        # longer invisible.
        "vault.FindingCandidate": "finding_candidates",
    }

    def post(self, request, bookmn, secpf):
        section = _section_of(bookmn, secpf)
        targets = LSSection.objects.filter(pk=section.pk) | section.descendants()

        spec = request.data or {}
        section_spec = spec.get("section") or {}
        contexts_spec = spec.get("contexts") or {}
        content_spec = spec.get("content") or {}

        section_essentials = section_spec.get("essentials") or []
        section_facets = section_spec.get("facets") or []
        context_facets = contexts_spec.get("facets") or []
        # Off by default: the identity on a group is human-made work, and the
        # group's candidate rows -- the scan's memory -- cascade away with it.
        include_identified = bool(contexts_spec.get("include_identified", False))
        content_essentials = content_spec.get("essentials") or []
        content_facets = content_spec.get("facets") or []

        self.deleted = {key: 0 for key in self.COUNTED.values()}
        self.preserved = {
            "identified_contexts": 0,
            # Absorbed digests of sections with no text of their own: there is
            # no own_* version to put back, so the summary stays and only the
            # flag comes down.
            "absorbed_without_own": 0,
        }
        # Removing 'absorbed' is not a deletion: the digest row stays and goes
        # back to describing the section alone.
        self.restored = {"absorbed_digests": 0}

        self._remove_section_level(targets, section_essentials, section_facets)
        self._remove_groupings(targets, context_facets, include_identified)
        self._remove_content_level(targets, content_essentials, content_facets)
        self._update_manifests(
            section,
            targets,
            section_essentials,
            section_facets,
            context_facets,
            content_essentials,
            content_facets,
        )

        return Response(
            {
                "status": "success",
                "deleted_counts": self.deleted,
                "restored_counts": self.restored,
                "preserved_counts": self.preserved,
            }
        )

    def _delete_counted(self, queryset):
        _, per_model = queryset.delete()
        for label, count in per_model.items():
            key = self.COUNTED.get(label)
            if key:
                self.deleted[key] += count

    def _remove_section_level(self, targets, essentials, facets):
        if "digest" in essentials:
            self._delete_counted(
                EssentialDigest.objects.filter(
                    in_section__in=targets, in_block__isnull=True
                )
            )
            # The pre-essentials summary record, which nothing writes any more
            # but old sections still carry.
            self._delete_counted(
                SectionInfoRecord.objects.filter(
                    of_section__in=targets, kind=SectionInfoRecord.Kind.SUMMARY
                )
            )

        if ABSORBED in essentials:
            self._restore_absorbed(targets)

        if "outline" in essentials:
            self._delete_counted(
                EssentialOutline.objects.filter(
                    in_section__in=targets, in_block__isnull=True
                )
            )

        if facets:
            facet_objects = FacetQuery.objects.filter(machine_name_plural__in=facets)
            # Section-level findings only, and an **exact scope match** rather
            # than "not content level": once segment-level findings exist, a
            # request to remove a section's findings must not take them with it.
            #
            # FindingContext rows are produced solely by clustering block-level
            # findings, so they belong to the content path below -- deleting
            # them here destroyed the block-derived groups of a facet whose
            # section-level findings were the only thing asked about.
            self._delete_counted(
                FindingOccurrence.objects.filter(
                    in_section__in=targets,
                    of_facet__in=facet_objects,
                    scope=FindingOccurrence.Scope.SECTION,
                )
            )
            self._delete_counted(
                SectionInfoRecord.objects.filter(
                    of_section__in=targets,
                    kind=SectionInfoRecord.Kind.NAMED_ENTITIES,
                )
            )

    def _restore_absorbed(self, targets):
        """
        Put the own-text versions back, **as a complete set**.

        A row holding an absorbed caption above an own-text theme would be worse
        than either. A section with no text of its own has nothing to restore, so
        its summary stays -- it is still the only description of that part of the
        book there is -- and the manifest update is what makes the next run write
        it again.
        """
        absorbed = EssentialDigest.objects.filter(
            in_section__in=targets, in_block__isnull=True, absorbed_at__isnull=False
        )
        restorable = absorbed.exclude(own_llm_summary__isnull=True).exclude(
            own_llm_summary=""
        )
        self.preserved["absorbed_without_own"] += absorbed.count() - restorable.count()
        self.restored["absorbed_digests"] += restorable.update(
            # Coalesce on the two that cannot be null: an own_caption that was
            # never written must not blank the caption.
            caption=Coalesce(F("own_caption"), F("caption")),
            theme=Coalesce(F("own_theme"), F("theme")),
            prose_summary=F("own_prose_summary"),
            brief_summary=F("own_brief_summary"),
            llm_summary=F("own_llm_summary"),
            absorbed_at=None,
        )

    def _remove_groupings(self, targets, facets, include_identified):
        """
        Just the groupings.

        `FindingOccurrence.of_context` is SET_NULL, so the block-level findings
        themselves stay put and go back to of_context=NULL -- which is exactly
        what the clustering pass selects, making them re-clusterable rather than
        lost.
        """
        if not facets:
            return

        facet_objects = FacetQuery.objects.filter(machine_name_plural__in=facets)
        contexts = FindingContext.objects.filter(
            in_section__in=targets, of_facet__in=facet_objects
        )
        if not include_identified:
            self.preserved["identified_contexts"] += contexts.filter(
                of_identity__isnull=False
            ).count()
            contexts = contexts.filter(of_identity__isnull=True)
        self._delete_counted(contexts)

    def _remove_content_level(self, targets, essentials, facets):
        if "digest" in essentials:
            self._delete_counted(
                EssentialDigest.objects.filter(
                    in_section__in=targets, in_block__isnull=False
                )
            )
            self._delete_counted(
                ContentInfoRecord.objects.filter(
                    of_content__in_section__in=targets,
                    kind=ContentInfoRecord.Kind.SUMMARY,
                )
            )

        if "outline" in essentials:
            # Nothing generates block-level outlines today, but the manifest key
            # is cleared regardless -- which without this would leave any such
            # record behind with nothing recording that it exists.
            self._delete_counted(
                EssentialOutline.objects.filter(
                    in_section__in=targets, in_block__isnull=False
                )
            )

        if facets:
            facet_objects = FacetQuery.objects.filter(machine_name_plural__in=facets)
            self._delete_counted(
                FindingContext.objects.filter(
                    in_section__in=targets, of_facet__in=facet_objects
                )
            )
            self._delete_counted(
                FindingOccurrence.objects.filter(
                    in_section__in=targets,
                    of_facet__in=facet_objects,
                    scope=FindingOccurrence.Scope.CONTENT,
                )
            )

    def _update_manifests(
        self,
        section,
        targets,
        section_essentials,
        section_facets,
        context_facets,
        content_essentials,
        content_facets,
    ):
        """
        Tell the manifests what is no longer done.

        A manifest flag is a claim that work finished. Deleting the work without
        clearing the flag leaves a section claiming its findings are clustered
        while holding none, and the next run never looks again -- so this half
        matters as much as the deleting.
        """
        cleared_essentials = list(section_essentials)
        if "digest" in section_essentials:
            # A deleted digest is what an ancestor's absorbed representation was
            # built from, so the ancestors above this subtree are no longer
            # absorbed either -- and the targets themselves cannot be, whatever
            # the caller listed.
            if ABSORBED not in cleared_essentials:
                cleared_essentials.append(ABSORBED)
            invalidate_absorbed_ancestors(section, operation="manual_removal")

        if section_essentials or section_facets or content_facets or context_facets:
            # Both paths destroy clustering: a grouping-only removal does it
            # directly, and removing the block findings leaves nothing to be
            # clustered either. Preserving the identified groups is no reason to
            # keep the flag -- standing it down lets the next run regroup the
            # detached findings and leave those groups alone.
            cleared_contexts = list(
                dict.fromkeys(list(content_facets) + list(context_facets))
            )
            for target in targets:
                remove_from_manifest(
                    SectionInfoRecord,
                    target,
                    facets=section_facets,
                    essentials=cleared_essentials,
                    facet_contexts=cleared_contexts,
                    operation="manual_removal",
                )

        if content_essentials or content_facets:
            remove_from_manifest_batch(
                ContentInfoRecord,
                list(LSContent.objects.filter(in_section__in=targets)),
                facets=content_facets,
                essentials=content_essentials,
                operation="manual_removal",
            )

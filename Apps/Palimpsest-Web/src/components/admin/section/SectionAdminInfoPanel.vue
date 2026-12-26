<template>
  <div class="section-admin-info-portal">
    <div class="admin-jobs-header">
      <h3 class="portal-section-title">Active Jobs</h3>
      <sl-icon-button name="arrow-clockwise" label="Reload" @click="fetchActiveBackgroundTask"></sl-icon-button>
    </div>

    <div v-if="activeBackgroundTask" class="active-task">
      <div class="active-task__goal">{{ describeGoal(activeBackgroundTask.goal) }}</div>
      <!-- A scan has no title, so its heading is who it is looking for. -->
      <div v-if="activeBackgroundTask.identity_name" class="active-task__title">{{ activeBackgroundTask.identity_name }}</div>
      <div v-else-if="activeBackgroundTask.title" class="active-task__title">{{ activeBackgroundTask.title }}</div>
      <div v-if="taskRoot" class="active-task__root">{{ taskRoot }}</div>
      <!-- Why a gather-info task is sitting still, when it is. The jobs below are queued,
           which is the truth, and a truth nobody can find is not much better than a lie. -->
      <div v-if="stalledLine" class="active-task__scan active-task__scan--parked">{{ stalledLine }}</div>
      <!-- The scan's progress is on the task, not on its jobs: a triage batch spans several
           of them, so this line is the only one that says whether anything is happening. -->
      <div
        v-if="scanLine"
        class="active-task__scan"
        :class="{ 'active-task__scan--parked': activeBackgroundTask.match_identity?.phase === 'dormant' }"
      >
        {{ scanLine }}
        <span v-if="activeBackgroundTask.last_sliced_at" class="active-task__sliced">
          last slice {{ formatStamp(activeBackgroundTask.last_sliced_at) }}
        </span>
      </div>

      <div class="job-list">
        <template v-for="row in jobRows" :key="row.job.id">
          <div
            class="job-row"
            :class="[
              `job-row--${row.state}`,
              {
                'job-row--current': row.job.in_section === props.sectionPath,
                'job-row--open': expandedJobId === row.job.id,
              },
            ]"
            :style="{ paddingLeft: `${row.depth * 0.6}rem` }"
            @click="toggleJob(row.job.id)"
          >
            <sl-tooltip :content="jobStateTooltip(row)" hoist>
              <span class="job-row__glyph">{{ jobGlyph(row.state) }}</span>
            </sl-tooltip>
            <span class="job-row__path" :title="row.job.in_section">{{ row.label }}</span>
            <!-- A scan job has no phase of its own: what it has is how many of this
                 section's unidentified mentions are still owed an answer. -->
            <sl-tooltip v-if="isScan" :content="remainingTooltip(row)" hoist>
              <span class="job-row__phase">{{ remainingLabel(row) }}</span>
            </sl-tooltip>
            <sl-tooltip v-else :content="row.job.gather_info_status.phase" hoist>
              <span class="job-row__phase">{{ phaseAbbrev(row.job.gather_info_status.phase) }}</span>
            </sl-tooltip>
            <span v-if="!isScan" class="job-row__facets">
              <sl-tooltip
                v-for="facetName in row.job.gather_info_status.remaining_facets || []"
                :key="facetName"
                :content="facetLabel(facetName)"
                hoist
              >
                <sl-badge variant="neutral" pill size="small" class="job-row__facet">{{ facetSymbol(facetName) }}</sl-badge>
              </sl-tooltip>
            </span>
            <sl-tooltip
              v-if="!isScan && row.job.gather_info_status.remaining_blocks?.length"
              content="Blocks left for the first remaining facet"
              hoist
            >
              <span class="job-row__blocks">{{ row.job.gather_info_status.remaining_blocks.length }}b</span>
            </sl-tooltip>
            <!-- A pyramid step that has been retried. The cap is 3, after which the step is
                 abandoned; the fix is to start the run again. -->
            <sl-tooltip
              v-else-if="!isScan && pyramidAttempts(row).length"
              :content="pyramidAttemptsTooltip(row)"
              hoist
            >
              <span class="job-row__blocks job-row__blocks--retry">×{{ pyramidAttemptsMax(row) }}</span>
            </sl-tooltip>
          </div>

          <transition name="expand">
            <div v-if="expandedJobId === row.job.id" class="job-detail">
              <div class="job-detail__rows">
                <div class="job-detail__row"><span class="job-detail__key">job</span><span class="job-detail__val">#{{ row.job.id }}</span></div>
                <div class="job-detail__row"><span class="job-detail__key">section</span><span class="job-detail__val">{{ row.job.in_section }}</span></div>
                <div class="job-detail__row"><span class="job-detail__key">started</span><span class="job-detail__val">{{ formatStamp(row.job.started_at) }}</span></div>
                <div class="job-detail__row"><span class="job-detail__key">stopped</span><span class="job-detail__val">{{ formatStamp(row.job.stopped_at) }}</span></div>
                <!-- Only when there is one: a job released between slices has no reason,
                     and an empty row would read as one that failed to load. -->
                <div v-if="row.job.stopped_reason" class="job-detail__row">
                  <span class="job-detail__key">gave up</span>
                  <span class="job-detail__val job-detail__val--gave-up">{{ describeStopReason(row.job.stopped_reason) }}</span>
                </div>
                <div class="job-detail__row"><span class="job-detail__key">finished</span><span class="job-detail__val">{{ formatStamp(row.job.finished_at) }}</span></div>
              </div>
              <pre class="job-detail__json">{{ JSON.stringify(row.job, null, 2) }}</pre>
            </div>
          </transition>
        </template>
      </div>
    </div>
    <div v-else class="no-active-task">No active background tasks</div>

    <sl-divider></sl-divider>

    <h3 class="portal-section-title">Section Insight</h3>
    <div class="section-insight-badges">
      <div class="insight-group">
        <div class="insight-group__label">Essentials</div>
        <div class="insight-group__badges">
          <sl-tooltip v-if="sectionData?.section.essentials?.digest" content="Digest Present" hoist>
            <sl-badge variant="success" pill size="small" class="interactive-badge" @click="toggleInfo('digest', 'digest', sectionData.section.essentials.digest)">D</sl-badge>
          </sl-tooltip>
          <sl-tooltip v-if="sectionData?.section.essentials?.outline" content="Outline Present" hoist>
            <sl-badge variant="success" pill size="small" class="interactive-badge" @click="toggleInfo('outline', 'outline', sectionData.section.essentials.outline)">O</sl-badge>
          </sl-tooltip>
          <span v-if="!sectionData?.section.essentials?.digest && !sectionData?.section.essentials?.outline" class="no-badges">-</span>
        </div>
      </div>

      <div v-for="group in sectionFindingGroups" :key="group.bucket" class="insight-group">
        <div class="insight-group__label">Findings ({{ group.bucket }})</div>
        <div class="insight-group__badges">
          <sl-tooltip v-for="badge in group.badges" :key="badge.key" :content="badge.facet.name" hoist>
            <sl-badge variant="neutral" pill size="small" class="facet-badge interactive-badge" @click="toggleInfo('occurrences', badge.key, badge)">
              {{ badge.facet.symbol }}
            </sl-badge>
          </sl-tooltip>
          <span v-if="group.badges.length === 0" class="no-badges">-</span>
        </div>
      </div>
    </div>

    <transition name="expand">
      <div v-if="expandedInfoType && expandedInfoType !== 'context'" class="expanded-info-container">
        <DigestInfo
            v-if="expandedInfoType === 'digest'"
            :digest="expandedInfoData"
        />

        <OutlineInfo
            v-else-if="expandedInfoType === 'outline'"
            :outline="expandedInfoData"
        />

        <div v-else class="occurrence-info-stack">
          <FindingOccurrenceInfo
              v-for="occ in expandedInfoData.occurrences"
              :key="occ.id"
              :occurrence="occ"
              :label="expandedInfoData.facet.name"
              :symbol="expandedInfoData.facet.symbol"
              :bucket="expandedInfoData.bucket"
              :render-method="facetsStore.getRenderMethodByPluralName(expandedInfoData.facet.machine_name_plural)"
          />
        </div>
      </div>
    </transition>

    <sl-divider></sl-divider>

    <h3 class="portal-section-title">Block Insight</h3>
    <div class="section-insight-badges">
      <div class="insight-group">
        <div class="insight-group__label">Contexts</div>
        <div class="insight-group__badges">
          <sl-tooltip v-for="badge in blockContextBadges" :key="badge.key" :content="badge.facet.name" hoist>
            <sl-badge variant="neutral" pill size="small" class="facet-badge interactive-badge" @click="toggleInfo('context', badge.key, badge)">
              {{ badge.facet.symbol }}
            </sl-badge>
          </sl-tooltip>
          <span v-if="blockContextBadges.length === 0" class="no-badges">-</span>
        </div>
      </div>
    </div>

    <transition name="expand">
      <div v-if="expandedInfoType === 'context'" class="expanded-info-container">
        <FindingContextInfo
            :contexts="expandedInfoData.contexts"
            :label="expandedInfoData.facet.name"
            :symbol="expandedInfoData.facet.symbol"
        />
      </div>
    </transition>

    <sl-divider></sl-divider>

    <h3 class="portal-section-title">Processing Manifest</h3>
    <div v-if="processingManifest" class="pm-manifest">
      <div class="insight-group">
        <div class="insight-group__label">Essentials</div>
        <div class="insight-group__badges">
          <sl-tooltip content="Digest" hoist>
            <sl-badge :variant="isEssentialCompleted('digest') ? 'success' : 'neutral'" pill size="small">D</sl-badge>
          </sl-tooltip>
          <sl-tooltip content="Outline" hoist>
            <sl-badge :variant="isEssentialCompleted('outline') ? 'success' : 'neutral'" pill size="small">O</sl-badge>
          </sl-tooltip>
          <sl-tooltip
            :content="isEssentialCompleted('absorbed') ? 'Absorbed: the summary stands for this section and everything beneath it' : 'Not absorbed: the summary covers this section only'"
            hoist
          >
            <sl-badge :variant="isEssentialCompleted('absorbed') ? 'success' : 'neutral'" pill size="small">A</sl-badge>
          </sl-tooltip>
        </div>
      </div>

      <div class="insight-group">
        <div class="insight-group__label">Facets</div>
        <div class="insight-group__badges">
          <sl-tooltip v-for="exp in sectionLevelFacets" :key="exp.facet.id" :content="exp.facet.name" hoist>
            <sl-badge
              :variant="hasSectionFacet(manifestCompleted, exp) ? 'success' : 'neutral'"
              pill
              size="small"
              class="facet-badge"
            >
              {{ exp.facet.symbol || exp.facet.machine_name_plural[0].toUpperCase() }}
            </sl-badge>
          </sl-tooltip>
          <span v-if="sectionLevelFacets.length === 0" class="no-badges">-</span>
        </div>
      </div>

      <div class="insight-group">
        <div class="insight-group__label">Contexts</div>
        <div class="insight-group__badges">
          <sl-tooltip
            v-for="exp in contextLevelFacets"
            :key="exp.facet.id"
            :content="`${exp.facet.name}: ${hasFacetContexts(manifestCompleted, exp) ? 'clustered' : 'not clustered'}`"
            hoist
          >
            <sl-badge
              :variant="hasFacetContexts(manifestCompleted, exp) ? 'success' : 'neutral'"
              pill
              size="small"
              class="facet-badge"
            >
              {{ exp.facet.symbol || exp.facet.machine_name_plural[0].toUpperCase() }}
            </sl-badge>
          </sl-tooltip>
          <span v-if="contextLevelFacets.length === 0" class="no-badges">-</span>
        </div>
      </div>

      <sl-details summary="Processing Log" class="pm-log-details">
        <div class="pm-log">
          <div v-for="(entry, index) in formattedLog" :key="index" class="pm-log-entry" :class="{ 'pm-log-entry--error': entry.errors?.length > 0 }">
            <div class="pm-log-entry__header">
              <span class="pm-log-entry__time">{{ new Date(entry.when).toLocaleString() }}</span>
            </div>
            <div v-if="Object.keys(entry.notes || {}).length > 0" class="pm-log-entry__notes">
              <div v-for="(val, key) in entry.notes" :key="key" class="pm-log-note">
                <span class="pm-log-note__key">{{ key }}:</span>
                <span class="pm-log-note__val">{{ val }}</span>
              </div>
            </div>
            <div v-if="entry.errors?.length > 0" class="pm-log-entry__errors">
              <div v-for="(err, errIdx) in entry.errors" :key="errIdx" class="pm-log-error">
                {{ err }}
              </div>
            </div>
          </div>
          <div v-if="formattedLog.length === 0" class="pm-log-empty">No log entries</div>
        </div>
      </sl-details>
    </div>
    <div v-else class="no-manifest">No manifest available</div>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue';
import { useAuth } from '../../../composables/useAuth';
import { apiFetch } from '../../../api';
import type {
  BackgroundJobStatus,
  BackgroundTask,
  BookStructure,
  FacetQuery,
  FindingContext,
  FindingContextMap,
  FindingOccurrence,
  SectionContentResponse,
} from '../../../types/library';
import DigestInfo from '../info/DigestInfo.vue';
import OutlineInfo from '../info/OutlineInfo.vue';
import FindingContextInfo from '../info/FindingContextInfo.vue';
import FindingOccurrenceInfo from '../info/FindingOccurrenceInfo.vue';
import { useFacetsStore } from '../../../stores/facets.ts';
import { useFacetExpectations } from '../../../composables/useFacetExpectations.ts';
import {
  buildJobRows,
  describeGoal,
  describeScan,
  describeStalledPhases,
  describeStopReason,
  jobGlyph,
  remainingContexts,
  taskRootPath,
  type JobRow,
} from '../../../utils/backgroundJobs';

/**
 * The left-hand admin pane for a section: what the backend is currently doing to it
 * (the background task tree), what it has found (section and block insight) and what
 * its processing manifest records as done.
 *
 * Read-only on the section itself - everything here is either fetched by the pane or
 * read off the payload the view already holds. The one write path is the Reload button.
 */

const props = defineProps<{
  machineName: string;
  sectionPath: string;
  bookStructure?: BookStructure;
  sectionData: SectionContentResponse | null;
}>();

const { isStaff } = useAuth();
const facetsStore = useFacetsStore();

const activeBackgroundTask = ref<BackgroundTask | null>(null);
// The task tree arrives whole, whichever section we query it from, so the expanded row is
// kept by job id rather than by position.
const expandedJobId = ref<number | null>(null);

// 'digest' | 'outline' | 'occurrences' (section-level findings) | 'context' (block-level)
const expandedInfoType = ref<string | null>(null);
// Identifies the badge that opened the panel ('digest', 'One:places', 'context:people', ...).
// Keyed rather than compared by payload identity: the badge payloads are rebuilt
// by a computed on every render, so identity comparison would never match.
const expandedInfoKey = ref<string | null>(null);
const expandedInfoData = ref<any>(null);

function toggleInfo(type: string, key: string, payload: any) {
  if (expandedInfoKey.value === key) {
    expandedInfoType.value = null;
    expandedInfoKey.value = null;
    expandedInfoData.value = null;
  } else {
    expandedInfoType.value = type;
    expandedInfoKey.value = key;
    expandedInfoData.value = payload;
  }
}

const processingManifest = computed(() => props.sectionData?.section.info?.processing_manifest);

function isEssentialCompleted(key: string) {
  return processingManifest.value?.completed.essentials.includes(key) ?? false;
}

// Which manifest list a facet is expected in depends on how it is applied, so the
// Facets and Contexts rows each show their own level's facets only. Clustering of block
// findings into FindingContexts is tracked separately from the facet extraction itself:
// a facet can be fully extracted at section level while its contexts are not yet grouped.
const manifestCompleted = computed(() => processingManifest.value?.completed);

const {
  sectionLevelFacets,
  contextLevelFacets,
  hasSectionFacet,
  hasFacetContexts,
} = useFacetExpectations(() => props.bookStructure?.book);

const formattedLog = computed(() => {
  if (!processingManifest.value?.log) return [];
  return [...processingManifest.value.log].reverse();
});

async function jsonOrNull<T>(res: Response): Promise<T | null> {
  const text = await res.text();
  return text ? JSON.parse(text) as T : null;
}

/** The section the task was started on; printed once above the rows. */
const taskRoot = computed(() => activeBackgroundTask.value ? taskRootPath(activeBackgroundTask.value.jobs) : '');

/** The task's jobs in tree order: the root section's job first, descendants indented. */
const jobRows = computed<JobRow[]>(() => activeBackgroundTask.value ? buildJobRows(activeBackgroundTask.value.jobs) : []);

/**
 * An identity scan reads differently from a gather-info run, and the rows have to follow:
 * a scan job has no phase, no facet list and no block cursor, so showing those columns for
 * one puts four empty cells beside every chapter.
 */
const isScan = computed(() => activeBackgroundTask.value?.goal === 'match-identity');

/** What the scan is doing, in a sentence; '' for any other goal. */
const scanLine = computed(() => activeBackgroundTask.value ? describeScan(activeBackgroundTask.value) : '');

/** Why a gather-info task is sitting still, when it is; '' when it is not. */
const stalledLine = computed(() => activeBackgroundTask.value ? describeStalledPhases(activeBackgroundTask.value) : '');

/**
 * The scan's cursor for one section. A section nobody has opened yet shows '?' rather than
 * '0 left': the counting is lazy, and "none left" would be a claim the runner has not made.
 */
function remainingLabel(row: JobRow): string {
  if (row.job.finished_at) return '✓';
  const remaining = remainingContexts(row.job);
  return remaining === null ? '?' : `${remaining}`;
}

function remainingTooltip(row: JobRow): string {
  if (row.job.finished_at) return 'Every mention in this chapter has been looked at';
  const remaining = remainingContexts(row.job);
  return remaining === null
    ? 'The runner has not opened this chapter yet, so nothing has been counted'
    : `${remaining} unidentified mention(s) in this chapter still to ask about`;
}

function toggleJob(id: number) {
  expandedJobId.value = expandedJobId.value === id ? null : id;
}

function formatStamp(stamp: string | null): string {
  return stamp ? new Date(stamp).toLocaleString() : '—';
}

/** The glyph is a single character, so the tooltip has to carry the whole story. */
function jobStateTooltip(row: JobRow): string {
  switch (row.state) {
    case 'running': return `Processing since ${formatStamp(row.job.started_at)}`;
    case 'stopped': return `Started ${formatStamp(row.job.started_at)}, stopped ${formatStamp(row.job.stopped_at)}`;
    case 'abandoned': return `Given up on ${formatStamp(row.job.stopped_at)}: ${describeStopReason(row.job.stopped_reason)}`;
    case 'finished': return `Finished ${formatStamp(row.job.finished_at)}`;
    default: return 'Queued: no thread has picked it up yet';
  }
}

// The phase names are far too long for a 20%-wide panel; the tooltip gives the full name.
const PHASE_ABBREV: Record<string, string> = {
  blocks_summarize: 'BS',
  blocks_find_facets: 'BF',
  section_cluster_findings: 'SC',
  section_find_facets: 'SF',
  section_essentials: 'SE',
  section_essentials_pyramid: 'SP',
};

function phaseAbbrev(phase: BackgroundJobStatus['phase']): string {
  return PHASE_ABBREV[phase] ?? phase;
}

/**
 * The pyramid walk reports retries instead of remaining blocks: one entry per step it has
 * had to try again, which is the only live sign that a run is struggling. The status
 * endpoint cannot show this - it always reports zero attempts.
 */
function pyramidAttempts(row: JobRow): [string, number][] {
  return Object.entries(row.job.gather_info_status.pyramid_attempts ?? {});
}

function pyramidAttemptsMax(row: JobRow): number {
  return pyramidAttempts(row).reduce((max, [, tries]) => Math.max(max, tries), 0);
}

function pyramidAttemptsTooltip(row: JobRow): string {
  return pyramidAttempts(row)
    .map(([step, tries]) => `${step}: ${tries} of 3 attempts`)
    .join('\n');
}

/** The facet's own symbol, falling back to its initial when the facet store has no entry. */
function facetSymbol(namePlural: string): string {
  return facetsStore.getFacetByPluralName(namePlural)?.symbol || namePlural.charAt(0).toUpperCase();
}

function facetLabel(namePlural: string): string {
  return facetsStore.getFacetByPluralName(namePlural)?.name || namePlural;
}

async function fetchActiveBackgroundTask() {
  if (!isStaff.value) return;
  try {
    const res = await apiFetch(`/testbooks/api/v1/book/${props.machineName}/section/${props.sectionPath}/active_background_task/`);
    if (res.ok) {
      activeBackgroundTask.value = await jsonOrNull<BackgroundTask>(res);
    }
  } catch (e) {
    console.error('Failed to fetch active background task:', e);
  }
}

interface SectionFindingBadge {
  key: string;
  bucket: string;
  facet: FacetQuery;
  occurrences: FindingOccurrence[];
}

/**
 * Concern: SECTION INSIGHT - the occurrences the section itself owns, per
 * bucket. These are NOT the block-level finding contexts; a badge here expands
 * the section_one/section_few/section_many occurrences that produced it, with
 * their extracted_data. One row per bucket; 'Many' is only shown once the
 * backend starts filling it.
 */
const sectionFindingGroups = computed<{ bucket: string; badges: SectionFindingBadge[] }[]>(() => {
  const findings = props.sectionData?.section.findings;

  const buildBadges = (bucket: 'section_one' | 'section_few' | 'section_many', label: string) => {
    const map = findings?.[bucket] ?? {};
    return Object.entries(map)
      .flatMap(([pluralName, occurrences]): SectionFindingBadge[] => {
        if (!occurrences?.length) return [];
        const facet = facetsStore.getFacetByPluralName(pluralName);
        if (!facet) return [];
        return [{ key: `${label}:${pluralName}`, bucket: label, facet, occurrences }];
      })
      .sort((a, b) => a.facet.id - b.facet.id);
  };

  const groups = [
    { bucket: 'One', badges: buildBadges('section_one', 'One') },
    { bucket: 'Few', badges: buildBadges('section_few', 'Few') },
  ];

  const many = buildBadges('section_many', 'Many');
  if (many.length > 0) groups.push({ bucket: 'Many', badges: many });

  return groups;
});

/** The real FindingContexts the API delivered for this section. */
const sectionContexts = computed<FindingContextMap>(() => props.sectionData?.section.findings?.contexts ?? {});

/**
 * Concern: BLOCK INSIGHT - the finding contexts, which group occurrences across
 * content blocks. They are delivered on the section only because a context can
 * span several blocks.
 */
const blockContextBadges = computed<{ key: string; facet: FacetQuery; contexts: FindingContext[] }[]>(() => {
  return Object.entries(sectionContexts.value)
    .flatMap(([pluralName, contexts]) => {
      if (!contexts?.length) return [];
      const facet = facetsStore.getFacetByPluralName(pluralName);
      if (!facet) return [];
      return [{ key: `context:${pluralName}`, facet, contexts }];
    })
    .sort((a, b) => a.facet.id - b.facet.id);
});

onMounted(() => {
  fetchActiveBackgroundTask();
  // Only this pane reads render_method off the facet applications, so the fetch lives
  // here. Not fatal if it fails - the occurrence info just loses its render method.
  facetsStore.fetchFacetApplications().catch(() => []);
});

watch(() => props.sectionPath, fetchActiveBackgroundTask);

// The expanded info holds slices of the payload, so a fresh one invalidates it.
watch(() => props.sectionData, () => {
  expandedInfoType.value = null;
  expandedInfoKey.value = null;
  expandedInfoData.value = null;
});

defineExpose({ refreshTask: fetchActiveBackgroundTask });
</script>

<style scoped>
.section-admin-info-portal {
  display: flex;
  flex-direction: column;
  gap: 1rem;
}

.portal-section-title {
  margin: 0;
  font-size: 0.9rem;
  font-weight: 600;
  color: var(--sl-color-warning-700);
  text-transform: uppercase;
  letter-spacing: 0.05em;
}

.admin-jobs-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
}

.active-task {
  background: var(--sl-color-neutral-100);
  padding: 0.75rem;
  border-radius: var(--sl-border-radius-medium);
  font-size: 0.85rem;
}

.active-task__goal {
  font-weight: 700;
  text-transform: uppercase;
  color: var(--sl-color-primary-700);
  font-size: 0.75rem;
  margin-bottom: 0.25rem;
}

.active-task__title {
  font-weight: 500;
  margin-bottom: 0.5rem;
}

.active-task__root {
  font-family: var(--sl-font-mono);
  font-size: 0.7rem;
  color: var(--sl-color-neutral-500);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

/* The scan's sentence, which is where a parked scan says why it parked. Wraps, unlike the
   path above it: the note is written for a person to read, not to be truncated. */
.active-task__scan {
  margin-top: 0.35rem;
  font-size: 0.72rem;
  line-height: 1.35;
  color: var(--sl-color-neutral-700);
}

.active-task__scan--parked {
  color: var(--sl-color-warning-700);
}

.active-task__sliced {
  display: block;
  font-family: var(--sl-font-mono);
  font-size: 0.65rem;
  color: var(--sl-color-neutral-500);
}

.job-list {
  border-top: 1px solid var(--sl-color-neutral-300);
  margin-top: 0.5rem;
  padding-top: 0.35rem;
}

.job-row {
  display: grid;
  grid-template-columns: auto minmax(0, 1fr) auto auto auto;
  align-items: center;
  gap: 0.3rem;
  padding: 0.1rem 0.2rem;
  border-left: 2px solid transparent;
  border-radius: var(--sl-border-radius-small);
  font-size: 0.75rem;
  cursor: pointer;
}

.job-row:hover {
  background: var(--sl-color-neutral-200);
}

.job-row--open {
  background: var(--sl-color-neutral-200);
}

/* The job for the section we are looking at; the rest of the tree is shown regardless. */
.job-row--current {
  border-left-color: var(--sl-color-primary-500);
}

.job-row__glyph {
  display: inline-block;
  width: 1ch;
  text-align: center;
  font-family: var(--sl-font-mono);
  color: var(--sl-color-neutral-600);
}

.job-row__path {
  font-family: var(--sl-font-mono);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.job-row__phase {
  font-family: var(--sl-font-mono);
  font-size: 0.7rem;
  color: var(--sl-color-neutral-500);
}

.job-row__facets {
  display: flex;
  gap: 0.1rem;
}

.job-row__facet::part(base) {
  font-size: 0.6rem;
  padding: 0 0.3rem;
}

.job-row__blocks {
  font-family: var(--sl-font-mono);
  font-size: 0.7rem;
  color: var(--sl-color-neutral-500);
}

.job-row__blocks--retry {
  color: var(--sl-color-danger-600);
  font-weight: 600;
}

.job-row--queued {
  color: var(--sl-color-neutral-400);
}

.job-row--queued .job-row__glyph {
  color: var(--sl-color-neutral-400);
}

.job-row--running .job-row__glyph {
  color: var(--sl-color-primary-600);
  animation: job-glyph-pulse 1.6s ease-in-out infinite;
}

.job-row--finished,
.job-row--finished .job-row__phase,
.job-row--finished .job-row__blocks {
  color: var(--sl-color-success-700);
}

.job-row--finished .job-row__glyph {
  color: var(--sl-color-success-600);
}

[data-theme="dark"] .job-row--finished,
[data-theme="dark"] .job-row--finished .job-row__phase,
[data-theme="dark"] .job-row--finished .job-row__blocks {
  color: var(--sl-color-success-300);
}

[data-theme="dark"] .job-row--finished .job-row__glyph {
  color: var(--sl-color-success-400);
}

/* Danger rather than neutral: a job nothing will come back to is the one row in this
   list that wants finding, and it sits among rows that look exactly like it. */
.job-row--abandoned,
.job-row--abandoned .job-row__phase,
.job-row--abandoned .job-row__blocks {
  color: var(--sl-color-danger-700);
}

.job-row--abandoned .job-row__glyph {
  color: var(--sl-color-danger-600);
}

[data-theme="dark"] .job-row--abandoned,
[data-theme="dark"] .job-row--abandoned .job-row__phase,
[data-theme="dark"] .job-row--abandoned .job-row__blocks {
  color: var(--sl-color-danger-300);
}

[data-theme="dark"] .job-row--abandoned .job-row__glyph {
  color: var(--sl-color-danger-400);
}

.job-detail__val--gave-up {
  color: var(--sl-color-danger-700);
}

[data-theme="dark"] .job-detail__val--gave-up {
  color: var(--sl-color-danger-300);
}

@keyframes job-glyph-pulse {
  0%, 100% { opacity: 1; }
  50% { opacity: 0.35; }
}

@media (prefers-reduced-motion: reduce) {
  .job-row--running .job-row__glyph {
    animation: none;
  }
}

.job-detail {
  margin: 0.25rem 0 0.5rem;
  padding: 0.4rem;
  /* The shared `expand` transition animates max-height, so the box has to clip. */
  overflow: hidden;
  background: var(--sl-color-neutral-50);
  border-radius: var(--sl-border-radius-small);
}

.job-detail__rows {
  display: grid;
  grid-template-columns: auto minmax(0, 1fr);
  gap: 0.1rem 0.4rem;
  font-size: 0.7rem;
  margin-bottom: 0.35rem;
}

.job-detail__row {
  display: contents;
}

.job-detail__key {
  color: var(--sl-color-neutral-500);
  text-transform: uppercase;
  letter-spacing: 0.02em;
}

.job-detail__val {
  font-family: var(--sl-font-mono);
  overflow-wrap: anywhere;
}

.job-detail__json {
  margin: 0;
  font-family: var(--sl-font-mono);
  font-size: 0.65rem;
  line-height: 1.35;
  max-height: 16rem;
  overflow: auto;
  background: var(--sl-color-neutral-100);
  padding: 0.35rem;
  border-radius: var(--sl-border-radius-small);
}

.no-active-task {
  font-size: 0.85rem;
  color: var(--sl-color-neutral-400);
  font-style: italic;
  text-align: center;
  padding: 1rem 0;
}

.section-insight-badges {
  display: flex;
  flex-direction: column;
  gap: 0.75rem;
}

.insight-group {
  display: flex;
  flex-direction: column;
  gap: 0.25rem;
}

.insight-group__label {
  font-size: 0.7rem;
  font-weight: 700;
  text-transform: uppercase;
  color: var(--sl-color-neutral-500);
}

.insight-group__badges {
  display: flex;
  flex-wrap: wrap;
  gap: 0.35rem;
  align-items: center;
}

.facet-badge {
  font-family: var(--sl-font-sans);
}

.no-badges {
  color: var(--sl-color-neutral-300);
  font-size: 0.8rem;
}

.pm-manifest {
  display: flex;
  flex-direction: column;
  gap: 0.75rem;
}

.pm-log-details {
  margin-top: 0.5rem;
}

.pm-log-details::part(base) {
  border: 1px solid var(--sl-color-neutral-200);
  border-radius: var(--sl-border-radius-medium);
}

.pm-log-details::part(header) {
  padding: 0.5rem 0.75rem;
  font-size: 0.85rem;
}

.pm-log-details::part(content) {
  padding: 0;
}

.pm-log {
  max-height: 300px;
  overflow-y: auto;
  font-size: 0.8rem;
  background: var(--sl-color-neutral-50);
}

.pm-log-entry {
  padding: 0.5rem 0.75rem;
  border-bottom: 1px solid var(--sl-color-neutral-200);
}

.pm-log-entry:last-child {
  border-bottom: none;
}

.pm-log-entry--error {
  background-color: var(--sl-color-danger-50);
}

.pm-log-entry__header {
  display: flex;
  justify-content: space-between;
  margin-bottom: 0.25rem;
}

.pm-log-entry__time {
  color: var(--sl-color-neutral-500);
  font-size: 0.75rem;
}

.pm-log-entry__notes {
  display: flex;
  flex-direction: column;
  gap: 0.15rem;
}

.pm-log-note {
  display: flex;
  gap: 0.5rem;
}

.pm-log-note__key {
  font-weight: 600;
  color: var(--sl-color-neutral-600);
  min-width: 60px;
}

.pm-log-note__val {
  color: var(--sl-color-neutral-800);
  word-break: break-all;
}

.pm-log-entry__errors {
  margin-top: 0.25rem;
  color: var(--sl-color-danger-600);
  font-weight: 500;
}

.pm-log-empty, .no-manifest {
  padding: 1rem;
  text-align: center;
  color: var(--sl-color-neutral-400);
  font-style: italic;
  font-size: 0.85rem;
}

.interactive-badge {
  cursor: pointer;
  transition: transform 0.2s ease;
}

.interactive-badge:hover {
  transform: scale(1.1);
}

.expanded-info-container {
  margin: 0.5rem 0;
  overflow: hidden;
}

.occurrence-info-stack {
  display: flex;
  flex-direction: column;
  gap: 0.5rem;
}

.expand-enter-active,
.expand-leave-active {
  transition: all 0.3s ease-in-out;
  max-height: 2000px;
}

.expand-enter-from,
.expand-leave-to {
  max-height: 0;
  opacity: 0;
  margin-top: 0;
  margin-bottom: 0;
}
</style>

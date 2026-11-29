<template>
  <div class="pyramid-panel">
    <div v-if="!report" class="pyramid-empty">
      {{ loading ? 'Reading the subtree…' : 'No pyramid status for this section' }}
    </div>

    <template v-else>
      <div class="pyramid-head">
        <sl-progress-bar :value="progress.percent" class="pyramid-bar"></sl-progress-bar>
        <sl-tooltip content="Reload the status" hoist>
          <sl-icon-button name="arrow-clockwise" label="Reload" :disabled="loading" @click="emit('refresh')"></sl-icon-button>
        </sl-tooltip>
      </div>

      <div class="pyramid-progress-line">
        {{ progress.done }}/{{ progress.total }} absorbed
        <span v-if="report.totals.vacuous" class="pyramid-muted">({{ report.totals.vacuous }} stub{{ report.totals.vacuous === 1 ? '' : 's' }} excluded)</span>
      </div>

      <!-- Every remaining step is one LLM call, and the two kinds mean different things:
           an up step adds, a down step can overwrite. So they are never summed here. -->
      <div class="pyramid-steps">
        <sl-tooltip content="Upward steps: each adds a subtree-level summary. Nothing existing is lost." hoist>
          <span class="pyramid-step-count">{{ split.ups.length }} up</span>
        </sl-tooltip>
        <span class="pyramid-muted">·</span>
        <sl-tooltip content="Downward steps: each writes or rewrites a section's own-text summary." hoist>
          <span class="pyramid-step-count" :class="{ 'pyramid-step-count--warn': split.downs.length > 0 }">{{ split.downs.length }} down</span>
        </sl-tooltip>
        <span v-if="report.totals.steps_abandoned" class="pyramid-muted">·</span>
        <sl-tooltip v-if="report.totals.steps_abandoned" content="Steps that failed three times and were given up on. Starting the run again repairs them." hoist>
          <span class="pyramid-step-count pyramid-step-count--danger">{{ report.totals.steps_abandoned }} abandoned</span>
        </sl-tooltip>
      </div>

      <div class="pyramid-next">
        <template v-if="nextStep">
          next
          <span class="pyramid-next__dir">{{ nextStep.direction }}</span>
          <span class="pyramid-next__path">{{ nextStep.path }}</span>
        </template>
        <template v-else>nothing owed</template>
      </div>

      <sl-alert v-if="legacy" variant="warning" open class="pyramid-legacy">
        <sl-icon slot="icon" name="exclamation-triangle"></sl-icon>
        This book still holds pre-pyramid summaries: the adopt command has not been run on it.
        Starting a run now will <strong>replace</strong> the existing summaries of the
        {{ legacyCount }} section{{ legacyCount === 1 ? '' : 's' }} marked pre-pyramid below.
      </sl-alert>

      <div class="pyramid-tree">
        <div
          v-for="row in report.sections"
          :key="row.path_full"
          class="pyramid-row"
          :class="[`pyramid-row--${rowState(row)}`, { 'pyramid-row--root': row.path_full === report.root }]"
          :style="{ paddingLeft: `${row.depth * 0.6}rem` }"
        >
          <sl-tooltip :content="row.path_full" hoist>
            <span class="pyramid-row__label">{{ row.label }}</span>
          </sl-tooltip>

          <sl-tooltip :content="stateTooltip(row)" hoist>
            <sl-badge :variant="stateVariant(row)" pill size="small" class="pyramid-row__chip">{{ stateLabel(row) }}</sl-badge>
          </sl-tooltip>

          <sl-tooltip :content="shapeTooltip(row)" hoist>
            <span class="pyramid-row__shape">{{ row.has_text ? 'T' : '—' }}{{ row.children ? `${row.children}s` : '' }}</span>
          </sl-tooltip>

          <sl-tooltip v-if="row.absorbed_at" :content="`Absorbed ${formatStamp(row.absorbed_at)}`" hoist>
            <span class="pyramid-row__stamp">{{ formatDay(row.absorbed_at) }}</span>
          </sl-tooltip>
          <span v-else class="pyramid-row__stamp pyramid-muted">—</span>

          <sl-tooltip v-if="row.attempts" :content="`${row.attempts} of 3 attempts used`" hoist>
            <span class="pyramid-row__attempts">×{{ row.attempts }}</span>
          </sl-tooltip>
          <span v-else class="pyramid-row__attempts"></span>
        </div>
      </div>
    </template>
  </div>
</template>

<script setup lang="ts">
import { computed } from 'vue';
import type { PyramidSectionRow, PyramidStatusReport } from '../../../types/library';
import {
  hasLegacy,
  parseStepKey,
  pyramidProgress,
  pyramidRowState,
  pyramidRowStateLabel,
  splitPyramidSteps,
} from '../../../utils/pyramidStatus';

/**
 * The subtree view of an essentials pyramid: how far it is absorbed, what a run started
 * now would cost, and where every section beneath this one stands.
 *
 * Read-only, and deliberately without a start button of its own - the run is started by
 * the Absorb tick in Gather Info, so there is one place a run can begin from. The report
 * is fetched by the panel that owns both, and the reload button leaves as an event for
 * the same reason.
 */

const props = defineProps<{
  report: PyramidStatusReport | null;
  loading?: boolean;
  /** What the Gather button would ask for, so the step split matches the ticks. */
  needs: string[];
}>();

const emit = defineEmits<{ refresh: [] }>();

const report = computed(() => props.report);

const progress = computed(() => props.report ? pyramidProgress(props.report) : { done: 0, total: 0, percent: 0 });

const split = computed(() => props.report
  ? splitPyramidSteps(props.report, props.needs)
  : { downs: [], ups: [] });

const nextStep = computed(() => parseStepKey(props.report?.next_step ?? null));

const legacy = computed(() => !!props.report && hasLegacy(props.report));
const legacyCount = computed(() => props.report?.sections.filter(r => r.legacy).length ?? 0);

const rowState = pyramidRowState;
const stateLabel = pyramidRowStateLabel;

const STATE_VARIANTS: Record<string, string> = {
  stub: 'neutral',
  legacy: 'warning',
  own: 'primary',
  absorbed: 'success',
};

function stateVariant(row: PyramidSectionRow): string {
  return STATE_VARIANTS[pyramidRowState(row)] ?? 'neutral';
}

const STATE_TOOLTIPS: Record<string, string> = {
  stub: 'No text and no subsections: it can never hold a summary',
  legacy: 'A pre-pyramid summary. A run will rewrite it',
  own: 'The summary covers this section only',
  absorbed: 'The summary covers this section and everything beneath it',
};

function stateTooltip(row: PyramidSectionRow): string {
  return STATE_TOOLTIPS[pyramidRowState(row)] ?? '';
}

function shapeTooltip(row: PyramidSectionRow): string {
  const text = row.has_text ? 'has text of its own' : 'no text of its own';
  const kids = row.children === 0 ? 'no subsections' : `${row.children} subsection${row.children === 1 ? '' : 's'}`;
  return `${text}, ${kids}`;
}

function formatStamp(stamp: string): string {
  return new Date(stamp).toLocaleString();
}

/** The rows are narrow; the full stamp lives in the tooltip. */
function formatDay(stamp: string): string {
  return new Date(stamp).toLocaleDateString();
}
</script>

<style scoped>
.pyramid-panel {
  display: flex;
  flex-direction: column;
  gap: 0.4rem;
  font-size: 0.8rem;
}

.pyramid-head {
  display: flex;
  align-items: center;
  gap: 0.25rem;
}

.pyramid-bar {
  flex: 1;
  --height: 0.5rem;
}

.pyramid-progress-line {
  font-size: 0.75rem;
  color: var(--sl-color-neutral-700);
}

.pyramid-steps {
  display: flex;
  align-items: center;
  gap: 0.3rem;
  font-size: 0.75rem;
}

.pyramid-step-count {
  font-family: var(--sl-font-mono);
  cursor: help;
}

.pyramid-step-count--warn {
  color: var(--sl-color-warning-700);
  font-weight: 600;
}

.pyramid-step-count--danger {
  color: var(--sl-color-danger-700);
  font-weight: 600;
}

.pyramid-next {
  font-size: 0.7rem;
  color: var(--sl-color-neutral-500);
}

.pyramid-next__dir {
  font-weight: 700;
  text-transform: uppercase;
}

.pyramid-next__path {
  font-family: var(--sl-font-mono);
}

.pyramid-muted {
  color: var(--sl-color-neutral-400);
}

.pyramid-legacy::part(base) {
  font-size: 0.75rem;
  padding: 0;
}

.pyramid-legacy::part(message) {
  padding: 0.5rem;
}

.pyramid-tree {
  max-height: 22rem;
  overflow-y: auto;
  border-top: 1px solid var(--sl-color-neutral-300);
  padding-top: 0.3rem;
}

/* The same density as the Active Jobs rows in the info pane: this pane is narrow, and the
   two trees are read the same way. */
.pyramid-row {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto auto auto auto;
  align-items: center;
  gap: 0.3rem;
  padding: 0.1rem 0.2rem;
  border-left: 2px solid transparent;
  border-radius: var(--sl-border-radius-small);
  font-size: 0.75rem;
}

.pyramid-row:hover {
  background: var(--sl-color-neutral-200);
}

/* The section the panel is open on; its descendants are listed under it. */
.pyramid-row--root {
  border-left-color: var(--sl-color-primary-500);
}

.pyramid-row--stub {
  color: var(--sl-color-neutral-400);
}

.pyramid-row__label {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  display: block;
}

.pyramid-row__chip::part(base) {
  font-size: 0.6rem;
  padding: 0 0.3rem;
}

.pyramid-row__shape,
.pyramid-row__stamp,
.pyramid-row__attempts {
  font-family: var(--sl-font-mono);
  font-size: 0.7rem;
  color: var(--sl-color-neutral-500);
}

.pyramid-row__attempts {
  color: var(--sl-color-danger-600);
}

.pyramid-empty {
  color: var(--sl-color-neutral-400);
  font-style: italic;
  text-align: center;
  padding: 0.75rem 0;
  font-size: 0.8rem;
}
</style>

<template>
  <div class="summary-info-record" :class="[depth !== undefined ? `summary-info-record--depth-${depth}` : '']">
    <div v-if="loading" class="summary-info-record__loading">
      <sl-spinner></sl-spinner>
      <span>Loading information...</span>
    </div>
    <div v-else-if="error" class="summary-info-record__error">
      <sl-badge variant="danger">{{ error }}</sl-badge>
    </div>
    <div v-else-if="data && hasInformation" class="summary-info-record__content">
      <div class="summary-info-record__grid">
        <div class="summary-info-record__main">
          <h4 v-if="data.essentials?.digest?.theme" class="summary-info-record__theme">{{ data.essentials.digest.theme }}</h4>
          <p v-if="data.essentials?.digest?.brief_summary" class="summary-info-record__brief">{{ data.essentials.digest.brief_summary }}</p>

          <div v-if="availableSummaries.length > 0" class="summary-info-record__summaries">
            <button
              v-for="summary in availableSummaries"
              :key="summary.key"
              type="button"
              class="facet-badge-button"
              :aria-expanded="isOpenSummary(summary.key)"
              :aria-controls="isOpenSummary(summary.key) ? popupId : undefined"
              @click="toggleSummary(summary.key, $event)"
            >
              <sl-badge pill class="summary-badge">{{ summary.label }}</sl-badge>
            </button>
          </div>

          <br v-if="sectionOneDescriptors.length > 0">

          <component
            v-for="descriptor in sectionOneDescriptors"
            :key="descriptor.key"
            :is="descriptor.component"
            v-bind="descriptor.props"
          />
        </div>
        <div class="summary-info-record__tags">
          <div v-for="[facetPlural, occurrences] in sectionFewGroups" :key="facetPlural" class="summary-info-record__tag-group">
            <span class="summary-info-record__tag-label">{{ getFacetLabel(facetPlural) }}:</span>
            <div class="summary-info-record__tag-list">
              <template v-for="occ in occurrences" :key="occ.id">
                <button
                  v-if="hasNameRoleText(occ.extracted_data)"
                  type="button"
                  class="facet-badge-button"
                  :aria-expanded="isOpenOccurrence(occ)"
                  :aria-controls="isOpenOccurrence(occ) ? popupId : undefined"
                  @click="toggleOccurrence(occ, $event)"
                >
                  <sl-badge
                    pill
                    class="facet-badge"
                    :style="{ '--facet-color': getFacetColor(facetPlural) }"
                  >
                    {{ occ.name }}
                  </sl-badge>
                </button>
                <sl-badge
                  v-else
                  pill
                  class="facet-badge"
                  :style="{ '--facet-color': getFacetColor(facetPlural) }"
                >
                  {{ occ.name }}
                </sl-badge>
              </template>
            </div>
          </div>
        </div>
      </div>
    </div>
    <div v-else-if="data && !hasInformation" class="summary-info-record__empty">
      (no information)
    </div>

    <DescriptorPopup
      :anchor="anchorEl"
      :open="popupOpen"
      :card-id="popupId"
      :label="popupLabel"
      :style="activeSummary ? { '--card-max-width': '40rem' } : undefined"
      @close="closePopup"
    >
      <component
        v-if="activeDescriptor"
        :is="activeDescriptor.component"
        v-bind="activeDescriptor.props"
      />
      <ProseSummary
        v-else-if="activeSummary"
        :title="activeSummary.label"
        :text="activeSummary.text"
        :breaks="activeSummary.breaks"
      />
    </DescriptorPopup>
  </div>
</template>

<script setup lang="ts">
import { computed, ref, onMounted, useId, watch } from 'vue';
import type {
  SectionInformationResponse,
  SectionFindings,
  SectionEssentials,
  FindingOccurrence
} from '../types/library';
import { apiFetch } from '../api';
import { useFacetsStore } from '../stores/facets';
import DescriptorPopup from './descriptors/DescriptorPopup.vue';
import ProseSummary from './descriptors/ProseSummary.vue';
import { resolveDescriptor, hasNameRoleText, type ResolvedDescriptor } from '../utils/descriptors';
import { facetOrderedEntries, byFindingName } from '../utils/findingOrder';

const props = defineProps<{
  machineName: string;
  sectionPath: string;
  depth?: number;
  findings?: SectionFindings | null;
  essentials?: SectionEssentials | null;
}>();

const facetsStore = useFacetsStore();

const internalData = ref<SectionInformationResponse | null>(null);

const data = computed<SectionInformationResponse | null>(() => {
  if (props.findings !== undefined || props.essentials !== undefined) {
    return {
      findings: props.findings ?? { contexts: {}, section_one: {}, section_few: {}, section_many: {} },
      essentials: props.essentials ?? null
    };
  }
  return internalData.value;
});

const loading = ref(false);
const error = ref<string | null>(null);

async function fetchData() {
  if (!props.machineName || !props.sectionPath) return;

  // Ensure stores are populated
  const storesPromise = Promise.all([
    facetsStore.fetchFacetQueries(),
    facetsStore.fetchFacetApplications(),
  ]);

  if (props.findings !== undefined || props.essentials !== undefined) {
    await storesPromise;
    return;
  }

  loading.value = true;
  error.value = null;

  try {
    await storesPromise;
    const response = await apiFetch(`/testbooks/api/v1/book/${props.machineName}/section/${props.sectionPath}/info/`);
    if (response.ok) {
      internalData.value = await response.json();
    } else {
      error.value = `Error: ${response.statusText}`;
    }
  } catch (e) {
    error.value = (e as Error).message;
  } finally {
    loading.value = false;
  }
}

onMounted(fetchData);

watch(() => props.sectionPath, () => {
  // Never leave a card hanging over a section it does not belong to.
  closePopup();
  fetchData();
});

const facetColors: Record<string, string> = {
  people: 'var(--sl-color-indigo-600)',
  events: 'var(--sl-color-emerald-600)',
  institutions: 'var(--sl-color-amber-600)',
  places: 'var(--sl-color-teal-600)',
  times: 'var(--sl-color-purple-600)',
  works: 'var(--sl-color-rose-600)',
};

function getFacetColor(facetPlural: string) {
  const facet = facetsStore.getFacetByPluralName(facetPlural);
  const name = facet?.machine_name_plural || facetPlural;
  return facetColors[name] || 'var(--sl-color-neutral-600)';
}

/**
 * Reading the store inside the computeds below - rather than resolving the facets
 * once up front - is what lets the order settle itself. On the props-driven path
 * (SectionDetailView, TableOfContents) the findings can arrive before the facet list
 * has loaded; Pinia tracks the read, so the strips re-sort as soon as it does.
 */
const facetByPlural = (name: string) => facetsStore.getFacetByPluralName(name);

const sectionOneDescriptors = computed<(ResolvedDescriptor & { key: string })[]>(() =>
  facetOrderedEntries(data.value?.findings?.section_one, facetByPlural)
    .flatMap(([facetPlural, occurrences]) => {
      const descriptor = resolveDescriptor(getRenderMethod(facetPlural), occurrences[0]?.extracted_data);
      return descriptor ? [{ key: facetPlural, ...descriptor }] : [];
    }));

/**
 * The tag groups: lowest facet id first, each group's pills A-Z. Both orders are
 * decided here because the payload carries neither - the buckets are JSON objects
 * and the occurrences inside one arrive in whatever order they were extracted.
 */
const sectionFewGroups = computed<[string, FindingOccurrence[]][]>(() =>
  facetOrderedEntries(data.value?.findings?.section_few, facetByPlural)
    // Copy before sorting: `occurrences` may be the very array held by the parent -
    // SectionDetailView passes `findings` straight down as a prop - and a computed
    // must not reorder it underneath its owner.
    .map(([facetPlural, occurrences]): [string, FindingOccurrence[]] =>
      [facetPlural, [...occurrences].sort(byFindingName)]));

// --- the card: one at a time, opened by a pill or by a summary button --------

/**
 * The two denser fields of the digest, offered as buttons beside the findings
 * pills. `breaks` is a fact about how each was written, not a house style: the
 * prose summary comes in paragraphs, while the machine summary tends to arrive
 * as wrapped lines that would otherwise collapse into a wall.
 */
const SUMMARY_FIELDS = [
  { key: 'prose_summary', label: 'Full Summary', breaks: false },
  { key: 'llm_summary', label: 'Machine Summary', breaks: true },
] as const;

type SummaryKey = (typeof SUMMARY_FIELDS)[number]['key'];

/** Only the fields this section actually has - an empty card is never openable. */
const availableSummaries = computed(() =>
  SUMMARY_FIELDS.filter(field => !!summaryText(field.key)));

function summaryText(key: SummaryKey): string {
  return data.value?.essentials?.digest?.[key]?.trim() || '';
}

/**
 * What the one card is showing. A discriminated union rather than two refs,
 * because the card is shared: opening a summary must close a pill's card and
 * the other way round, and one ref makes that true by construction.
 */
type ActivePopup =
  | { kind: 'occurrence'; occ: FindingOccurrence }
  | { kind: 'summary'; key: SummaryKey };

const activePopup = ref<ActivePopup | null>(null);
const anchorEl = ref<HTMLElement | null>(null);
// Unique per information record — a table of contents mounts many of these.
const popupId = useId();

// section_few has no render method of its own yet, so we tacitly pretend the
// facet is configured for 'name_role_text'. Once a section_few render method is
// configurable, this is the single line to change.
const SECTION_FEW_RENDER_METHOD = 'name_role_text';

const activeDescriptor = computed<ResolvedDescriptor | null>(() =>
  activePopup.value?.kind === 'occurrence'
    ? resolveDescriptor(SECTION_FEW_RENDER_METHOD, activePopup.value.occ.extracted_data)
    : null
);

const activeSummary = computed(() => {
  if (activePopup.value?.kind !== 'summary') return null;
  const key = activePopup.value.key;
  const field = SUMMARY_FIELDS.find(f => f.key === key);
  const text = summaryText(key);
  // The text can go away under an open card: the section findings reload, or a
  // sectionPath change races the watch below.
  return field && text ? { ...field, text } : null;
});

// Open on content, not on intent, so neither path can raise an empty card.
const popupOpen = computed(() => !!activeDescriptor.value || !!activeSummary.value);

const popupLabel = computed(() =>
  activePopup.value?.kind === 'occurrence'
    ? activePopup.value.occ.name
    : activeSummary.value?.label);

const isOpenOccurrence = (occ: FindingOccurrence) =>
  activePopup.value?.kind === 'occurrence' && activePopup.value.occ.id === occ.id;

const isOpenSummary = (key: SummaryKey) =>
  activePopup.value?.kind === 'summary' && activePopup.value.key === key;

function toggleOccurrence(occ: FindingOccurrence, event: MouseEvent) {
  if (isOpenOccurrence(occ)) {
    closePopup();
    return;
  }
  anchorEl.value = event.currentTarget as HTMLElement;
  activePopup.value = { kind: 'occurrence', occ };
}

function toggleSummary(key: SummaryKey, event: MouseEvent) {
  if (isOpenSummary(key)) {
    closePopup();
    return;
  }
  anchorEl.value = event.currentTarget as HTMLElement;
  activePopup.value = { kind: 'summary', key };
}

function closePopup() {
  activePopup.value = null;
  anchorEl.value = null;
}

const hasInformation = computed(() => {
  if (!data.value) return false;
  const hasDigest = !!(data.value.essentials?.digest && (data.value.essentials.digest.theme || data.value.essentials.digest.brief_summary || data.value.essentials.digest.prose_summary || data.value.essentials.digest.llm_summary));
  const hasSectionOne = sectionOneDescriptors.value.length > 0;
  const hasSectionFew = !!data.value.findings?.section_few && Object.values(data.value.findings.section_few).some(occ => occ.length > 0);
  return hasDigest || hasSectionOne || hasSectionFew;
});

function getRenderMethod(facetPlural: string) {
  return facetsStore.getRenderMethodByPluralName(facetPlural);
}

function getFacetLabel(facetPlural: string) {
  const facet = facetsStore.getFacetByPluralName(facetPlural);
  return facet?.name || facetPlural;
}
</script>

<style scoped>
.summary-info-record {
  padding: 1rem;
  background: var(--color-bg-muted, #f8f9fa);
  border-bottom: 1px solid var(--color-border, #dee2e6);
}

.summary-info-record__loading {
  display: flex;
  align-items: center;
  gap: 0.5rem;
  font-size: 0.9rem;
  color: var(--color-text-muted);
}

.summary-info-record__empty {
  font-size: 0.8rem;
  color: var(--color-text-muted);
  font-style: italic;
}

.summary-info-record__grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 2rem;
}

.summary-info-record__theme {
  margin: 0 0 0.5rem 0;
  color: var(--sl-color-primary-700);
  font-size: 1rem;
  font-weight: 400;
}

.summary-info-record__brief {
  margin: 0;
  font-size: 0.9rem;
  color: var(--color-text);
  line-height: 1.5;
}

.summary-info-record__tag-group {
  margin-bottom: 0.75rem;
  display: flex;
  align-items: flex-start;
  gap: 0.5rem;
}

.summary-info-record__tag-label {
  font-size: 0.75rem;
  color: var(--color-text-muted);
  width: 80px;
  flex-shrink: 0;
  padding-top: 2px;
}

.summary-info-record__tag-list {
  display: flex;
  flex-wrap: wrap;
  gap: 0.25rem;
}

/* Summary buttons sit with the prose, not with the findings: outlined rather
   than filled, so they read as a way in to more text and not as another pill. */
.summary-info-record__summaries {
  display: flex;
  flex-wrap: wrap;
  gap: 0.35rem;
  margin-top: 0.6rem;
}

.summary-badge::part(base) {
  background-color: transparent;
  border-color: var(--sl-color-neutral-400);
  color: var(--color-text-muted);
  font-weight: 500;
}

.facet-badge-button:hover .summary-badge::part(base),
.facet-badge-button[aria-expanded="true"] .summary-badge::part(base) {
  border-color: var(--sl-color-primary-600);
  color: var(--sl-color-primary-700);
}

.facet-badge::part(base) {
  background-color: var(--facet-color);
  border-color: var(--facet-color);
  color: #fff;
}

/* A pill that can be opened. Looks exactly like a plain pill; the button is
   only there for the pointer, keyboard activation and focus ring. */
.facet-badge-button {
  display: inline-flex;
  padding: 0;
  margin: 0;
  border: none;
  background: none;
  font: inherit;
  color: inherit;
  cursor: pointer;
  border-radius: 999px;
}

.facet-badge-button:focus-visible {
  outline: var(--sl-focus-ring);
  outline-offset: var(--sl-focus-ring-offset, 1px);
}

.summary-info-record__markdown :deep(p) {
  margin-bottom: 1rem;
  line-height: 1.6;
}

.summary-info-record__markdown :deep(p:last-child) {
  margin-bottom: 0;
}

div.summary-info-record--depth-0 { padding-left: 8rem; }
div.summary-info-record--depth-1 { padding-left: 9.5rem; }
div.summary-info-record--depth-2 { padding-left: 11rem; }
div.summary-info-record--depth-3 { padding-left: 12.5rem; }
div.summary-info-record--depth-4 { padding-left: 14rem; }
div.summary-info-record--depth-5 { padding-left: 15.5rem; }

@media (max-width: 768px) {
  .summary-info-record__grid {
    grid-template-columns: 1fr;
    gap: 1rem;
  }
}
</style>

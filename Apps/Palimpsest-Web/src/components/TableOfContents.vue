<template>
  <div class="toc-wrapper">
    <div class="toc" :class="{ 
      'toc--hide-discussions': !props.showDiscussions,
      'toc--staff': isStaff,
      'toc--user': !isStaff
    }">

      <!-- Book-wide discussion rows -->
      <div
        v-if="props.showDiscussions && !props.rootSectionPF && (activeBook?.conversations?.length || activeBook?.question_answers?.length || activeBook?.studynotes?.length)"
        class="toc__row toc__row--book-level"
      >
        <sl-icon name="book" class="toc__book-icon" />
        <span class="toc__title">Book-wide discussions</span>

        <div class="toc__badges">
          <a
            v-for="ref in activeBook?.conversations"
            :key="'conv-' + ref.id"
            :href="getConversationHref(ref)"
            target="_blank"
            rel="noopener noreferrer"
            class="toc__badge toc__badge--conversation"
            :class="{ 'toc__badge--unpinned': !ref.is_pinned }"
            :title="ref.title || 'Conversation'"
            @click.stop="showConversation(ref, $event)"
          >
            {{ ref.is_pinned ? ref.title : '•' }}
          </a>

          <a
            v-for="ref in activeBook?.question_answers"
            :key="'qa-' + ref.id"
            :href="getQuestionAnswerHref(ref)"
            target="_blank"
            rel="noopener noreferrer"
            class="toc__badge toc__badge--qa"
            :class="{ 'toc__badge--unpinned': !ref.is_pinned }"
            :title="ref.title || 'Q&A'"
            @click.stop="showQuestionAnswer(ref, $event)"
          >
            {{ ref.is_pinned ? ref.title : '•' }}
          </a>

          <a
            v-for="ref in activeBook?.studynotes"
            :key="'note-' + ref.id"
            :href="getStudyNoteHref(ref)"
            target="_blank"
            rel="noopener noreferrer"
            class="toc__badge toc__badge--studynote"
            :class="{ 'toc__badge--unpinned': !ref.is_pinned }"
            :title="ref.title || 'Study Note'"
            @click.stop="showStudyNote(ref, $event)"
          >
            {{ ref.is_pinned ? ref.title : '•' }}
          </a>
        </div>
      </div>

      <!-- Section rows -->
      <template v-for="entry in allEntries" :key="entry.section.path_full">
        <div
          v-show="isVisible(entry)"
          class="toc__row"
          :class="[`toc__row--depth-${entry.depth}`, {
            'toc__row--ancestor': entry.isAncestor,
            'toc__row--descendant': entry.isDescendant,
            'toc__row--selected': props.selectedIds?.includes(entry.section.id)
          }]"
        >
          <span
            class="toc__badge toc__badge--id"
            @click.stop="toggleSummary(entry)"
          >
            {{ entry.section.path_coded ?? entry.section.path_full }}
          </span>

          <sl-tooltip hoist>
            <div slot="content" class="pm-tooltip">
              <div class="pm-tooltip__group">
                <span class="pm-tooltip__group-label">Essentials</span>
                <span class="pm-tooltip__item" :class="{'pm-tooltip__item--dimmed': !isEssentialCompleted(entry.section, 'digest')}">Digest</span>
                <span class="pm-tooltip__item" :class="{'pm-tooltip__item--dimmed': !isEssentialCompleted(entry.section, 'outline')}">Outline</span>
              </div>
              <div class="pm-tooltip__group" v-if="sectionLevelFacets.length">
                <span class="pm-tooltip__group-label">Facets (section)</span>
                <span v-for="exp in sectionLevelFacets" :key="exp.facet.id"
                      class="pm-tooltip__item"
                      :class="{'pm-tooltip__item--dimmed': !hasSectionFacet(completedFor(entry.section), exp)}">
                  {{ exp.facet.symbol }} {{ exp.facet.name }}
                </span>
              </div>
              <div class="pm-tooltip__group" v-if="contextLevelFacets.length">
                <span class="pm-tooltip__group-label">Facets (contexts)</span>
                <span v-for="exp in contextLevelFacets" :key="exp.facet.id"
                      class="pm-tooltip__item"
                      :class="{'pm-tooltip__item--dimmed': !hasFacetContexts(completedFor(entry.section), exp)}">
                  {{ exp.facet.symbol }} {{ exp.facet.name }}
                </span>
              </div>
              <div class="pm-tooltip__log" v-if="isStaff && entry.section.info?.processing_manifest?.log?.length">
                <div v-for="(log, idx) in entry.section.info.processing_manifest.log" :key="idx" class="pm-tooltip__log-entry">
                  {{ formatLog(log) }}
                </div>
              </div>
            </div>

            <!-- Staff Badge -->
            <span v-if="isStaff" class="toc__badge toc__badge--pm toc__badge--pm-admin">
              <span v-for="(item, idx) in getAdminPmItems(entry.section)" 
                    :key="idx"
                    class="toc__pm-letter"
                    :class="pmLetterClass(item.state)">
                {{ item.label }}
              </span>
            </span>

            <!-- User Badge -->
            <span v-else class="toc__badge toc__badge--pm" :class="userBadgeClass(entry.section)">
              {{ userBadgeText(entry.section) }}
            </span>
          </sl-tooltip>

          <sl-icon
            v-if="entry.hasChildren && !entry.isAncestor"
            :name="isCollapsed(entry.section.path_full) ? 'chevron-right' : 'chevron-down'"
            class="toc__chevron"
            @click.stop="toggle(entry.section.path_full)"
          />
          <span v-else class="toc__chevron-spacer" />

          <router-link
            v-if="props.mode === 'nav'"
            class="toc__title"
            :to="`/study/${props.machineName}/section/${entry.section.path_full}`"
          >
            {{ entry.section.title_text }}
          </router-link>
          <span
            v-else
            class="toc__title toc__title--selectable"
            @click.stop="emit('select', { section: entry.section, event: $event })"
            @contextmenu.stop.prevent="emit('select', { section: entry.section, event: $event })"
          >
            {{ entry.section.title_text }}
          </span>

          <span class="toc__pages">
            <template v-if="entry.section.pageinfo?.first_page">
              {{ entry.section.pageinfo.first_page?.page_name }}{{ entry.section.pageinfo?.last_page ? ' - ' + entry.section.pageinfo?.last_page.page_name : '' }}
            </template>
          </span>

          <div v-if="props.showDiscussions" class="toc__badges">
            <a
              v-for="ref in entry.section.conversations"
              :key="'conv-' + ref.id"
              :href="getConversationHref(ref)"
              target="_blank"
              rel="noopener noreferrer"
              class="toc__badge toc__badge--conversation"
              :class="{ 'toc__badge--unpinned': !ref.is_pinned }"
              :title="ref.title || 'Conversation'"
              @click.stop="showConversation(ref, $event)"
            >
              {{ ref.is_pinned ? ref.title : '•' }}
            </a>

            <a
              v-for="ref in entry.section.question_answers"
              :key="'qa-' + ref.id"
              :href="getQuestionAnswerHref(ref)"
              target="_blank"
              rel="noopener noreferrer"
              class="toc__badge toc__badge--qa"
              :class="{ 'toc__badge--unpinned': !ref.is_pinned }"
              :title="ref.title || 'Q&A'"
              @click.stop="showQuestionAnswer(ref, $event)"
            >
              {{ ref.is_pinned ? ref.title : '•' }}
            </a>

            <a
              v-for="ref in entry.section.studynotes"
              :key="'note-' + ref.id"
              :href="getStudyNoteHref(ref)"
              target="_blank"
              rel="noopener noreferrer"
              class="toc__badge toc__badge--studynote"
              :class="{ 'toc__badge--unpinned': !ref.is_pinned }"
              :title="ref.title || 'Study Note'"
              @click.stop="showStudyNote(ref, $event)"
            >
              {{ ref.is_pinned ? ref.title : '•' }}
            </a>
          </div>
        </div>

        <SectionInformation
          v-if="isVisible(entry) && tocState.summaries[entry.section.path_full]"
          :machine-name="props.machineName"
          :section-path="entry.section.path_full"
          :depth="entry.depth"
          :findings="entry.section.path_full === props.rootSectionPF ? props.findings : undefined"
          :essentials="entry.section.path_full === props.rootSectionPF ? props.essentials : undefined"
        />
      </template>
    </div>

    <StudyWorkspaceDialog
      v-model:open="isDialogOpen"
      :type="type"
      :loading="loading"
      :error="error"
      :data="data"
      :linking-ref="linkingRef"
      @title-updated="handleTitleUpdated"
      @pin-updated="handlePinUpdated"
      @note-updated="handleNoteUpdated"
      @turn-note-updated="handleTurnNoteUpdated"
      @turn-added="handleTurnAdded"
      @content-updated="handleContentUpdated"
    />
  </div>
</template>

<script setup lang="ts">
import { computed, ref, watch, onMounted } from 'vue';
import { RouterLink, useRouter } from 'vue-router';
import type {Book, BookStructure, Section, SectionFindings, SectionEssentials, PMCompleted} from '../types/library';
import type { Conversation, ConversationRef, ConversationTurn, QuestionAnswer, QuestionAnswerRef, StudyNote, StudyNoteRef } from '../types/study';
import { useStudyWorkspaceItem } from '../composables/useStudyWorkspaceItem';
import { useAuth } from '../composables/useAuth';
import SectionInformation from './SectionInformation.vue';
import StudyWorkspaceDialog from './studyworkspaces/StudyWorkspaceDialog.vue';
import { useLibraryStore } from '../stores/library';
import { useFacetsStore } from '../stores/facets';
import { useFacetExpectations, type FacetState } from '../composables/useFacetExpectations';
import { apiFetch } from '../api';
import {
  expandThroughDepth as expandThrough,
  collapseFromDepth as collapseFrom,
  type TocExpansion,
} from '../utils/tocExpansion';

const props = withDefaults(defineProps<{
  bookStructure?: BookStructure,
  book?: Book,
  machineName: string,
  rootSectionPF?: string,
  mode?: 'nav' | 'select',
  showDiscussions?: boolean,
  selectedIds?: number[],
  findings?: SectionFindings | null,
  essentials?: SectionEssentials | null
}>(), {
  mode: 'nav',
  showDiscussions: true,
  selectedIds: () => []
});

const libraryStore = useLibraryStore();
const facetsStore = useFacetsStore();
const { isStaff } = useAuth();

const internalBook = ref<Book | null>(null);
const internalStructure = ref<BookStructure | null>(null);

const activeBook = computed(() => props.book || internalBook.value || props.bookStructure?.book || libraryStore.books.find(b => b.machine_name === props.machineName));
const activeStructure = computed(() => props.bookStructure || internalStructure.value);

const {
  expectations,
  sectionLevelFacets,
  contextLevelFacets,
  hasSectionFacet,
  hasFacetContexts,
  facetState,
  allFacetsOk,
} = useFacetExpectations(() => activeBook.value);

async function initializeData() {
  if (!props.bookStructure) {
    try {
      const res = await apiFetch(`/testbooks/api/v1/book/${props.machineName}/structure/?tree_depth=5&qas=1&conversations=1&studynotes=1&ref_title=1&pageinfo=1&path_coded=1&pm=1`);
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      internalStructure.value = await res.json();
    } catch (e) {
      console.error('Failed to fetch book structure', e);
    }
  }

  if (!activeBook.value) {
    await libraryStore.fetchBook(props.machineName);
  }
}

onMounted(() => {
  facetsStore.fetchFacetQueries();
  initializeData();
});

watch(() => props.machineName, () => {
  initialized = false;
  internalStructure.value = null;
  internalBook.value = null;
  initializeData();
});

const emit = defineEmits<{
  (e: 'select', payload: { section: Section, event: MouseEvent }): void;
}>();

const STORAGE_PREFIX = 'palimpsest:toc';


interface TocEntry {
  section: Section;
  depth: number;
  hasChildren: boolean;
  isAncestor?: boolean;
  isDescendant?: boolean;
}

interface TocState {
  depth: number;
  overrides: Record<string, boolean>; // path_full -> isCollapsed
  summaries: Record<string, boolean>; // path_full -> isSummaryExpanded
}

const tocState = ref<TocState>({
  depth: 1,
  overrides: {},
  summaries: {}
});

const CONSOLIDATED_STORAGE_KEY = computed(() => {
  const root = props.rootSectionPF || 'all';
  return `${STORAGE_PREFIX}:state:${props.machineName}:${root}`;
});

function saveState() {
  localStorage.setItem(CONSOLIDATED_STORAGE_KEY.value, JSON.stringify(tocState.value));
}

const router = useRouter();
const { loading, error, data, type, linkingRef, loadItem } = useStudyWorkspaceItem();
const isDialogOpen = ref(false);

function walkTree(sections: Section[], depth: number, result: TocEntry[] = []): TocEntry[] {
  for (const s of sections) {
    if (!s.level_type) continue;
    const hasChildren = !!(s.subsections?.length);
    result.push({ section: s, depth, hasChildren, isDescendant: true });
    if (s.subsections?.length) {
      walkTree(s.subsections, depth + 1, result);
    }
  }
  return result;
}

function findPath(sections: Section[], targetPath: string): Section[] {
  for (const s of sections) {
    if (s.path_full === targetPath) return [s];
    if (targetPath.startsWith(s.path_full + '.') && s.subsections) {
      const subPath = findPath(s.subsections, targetPath);
      if (subPath.length) return [s, ...subPath];
    }
  }
  return [];
}

const mainFlow = computed(() => activeStructure.value?.flows.find(f => f.name === 'main'));

const allEntries = computed<TocEntry[]>(() => {
  const root = mainFlow.value?.tree;
  if (!root?.subsections?.length) return [];

  if (props.rootSectionPF) {
    const path = findPath(root.subsections, props.rootSectionPF);
    if (!path.length) return [];

    const entries: TocEntry[] = [];
    // Ancestors (all but the last one in path)
    for (let i = 0; i < path.length - 1; i++) {
      entries.push({
        section: path[i],
        depth: i,
        hasChildren: true,
        isAncestor: true
      });
    }

    // The target section and its children
    const target = path[path.length - 1];
    entries.push({
      section: target,
      depth: path.length - 1,
      hasChildren: !!target.subsections?.length,
    });

    if (target.subsections?.length) {
      walkTree(target.subsections, path.length, entries);
    }
    return entries;
  }

  return walkTree(root.subsections, 0);
});

let initialized = false;

watch([() => props.rootSectionPF, () => props.machineName], () => {
  initialized = false;
});

watch(allEntries, (entries) => {
  if (!initialized && entries.length > 0) {
    const stored = localStorage.getItem(CONSOLIDATED_STORAGE_KEY.value);
    if (stored) {
      try {
        const parsed = JSON.parse(stored);
        tocState.value = {
          depth: typeof parsed.depth === 'number' ? parsed.depth : 1,
          overrides: parsed.overrides || {},
          summaries: parsed.summaries || {}
        };
      } catch (e) {
        console.error('Failed to parse TOC state', e);
      }
    } else {
      // Legacy migration or default logic
      let threshold = 1;
      if (props.rootSectionPF) {
        const targetEntry = entries.find(e => e.section.path_full === props.rootSectionPF);
        if (targetEntry) {
          threshold = targetEntry.depth + 2;
        }
      }

      const newOverrides: Record<string, boolean> = {};
      const newSummaries: Record<string, boolean> = {};

      for (const entry of entries) {
        const path = entry.section.path_full;

        // Migration from old keys
        const oldCollapsedKey = `${STORAGE_PREFIX}:collapsed:${props.machineName}:${props.rootSectionPF || 'all'}:${path}`;
        const storedCollapsed = localStorage.getItem(oldCollapsedKey);
        if (storedCollapsed !== null) {
          const isCollapsedValue = storedCollapsed === 'true';
          const defaultCollapsed = entry.depth >= threshold;
          if (isCollapsedValue !== defaultCollapsed) {
            newOverrides[path] = isCollapsedValue;
          }
          localStorage.removeItem(oldCollapsedKey);
        }

        const oldSummaryKey = `${STORAGE_PREFIX}:summary:${props.machineName}:${props.rootSectionPF || 'all'}:${path}`;
        const storedSummary = localStorage.getItem(oldSummaryKey);
        if (storedSummary !== null) {
          if (storedSummary === 'true') {
            newSummaries[path] = true;
          }
          localStorage.removeItem(oldSummaryKey);
        }
      }

      tocState.value = {
        depth: threshold,
        overrides: newOverrides,
        summaries: newSummaries
      };
      saveState();
    }
    initialized = true;
  }
}, { immediate: true });

function expandAncestorsOfSelected() {
  if (!props.selectedIds || props.selectedIds.length === 0) return;

  let changed = false;

  props.selectedIds.forEach(id => {
    const entry = allEntries.value.find(e => e.section.id === id);
    if (entry) {
      const parts = entry.section.path_full.split('.');
      let currentPath = '';
      for (let i = 0; i < parts.length - 1; i++) {
        if (currentPath) currentPath += '.';
        currentPath += parts[i];

        const ancestorEntry = allEntries.value.find(e => e.section.path_full === currentPath);
        if (!ancestorEntry) continue;

        if (isCollapsed(currentPath)) {
          const defaultCollapsed = ancestorEntry.depth >= tocState.value.depth;
          if (defaultCollapsed) {
            tocState.value.overrides[currentPath] = false;
          } else {
            delete tocState.value.overrides[currentPath];
          }
          changed = true;
        }
      }
    }
  });

  if (changed) {
    saveState();
  }
}

watch([() => props.selectedIds, allEntries], expandAncestorsOfSelected, { immediate: true });

function isCollapsed(pathFull: string): boolean {
  if (tocState.value.overrides[pathFull] !== undefined) {
    return tocState.value.overrides[pathFull];
  }
  const entry = allEntries.value.find(e => e.section.path_full === pathFull);
  if (!entry) return false;
  return entry.depth >= tocState.value.depth;
}

function toggle(pathFull: string) {
  const currentState = isCollapsed(pathFull);
  const newState = !currentState;

  const entry = allEntries.value.find(e => e.section.path_full === pathFull);
  if (!entry) return;

  const defaultCollapsed = entry.depth >= tocState.value.depth;

  if (newState === defaultCollapsed) {
    delete tocState.value.overrides[pathFull];
  } else {
    tocState.value.overrides[pathFull] = newState;
  }
  saveState();
}

function toggleSummary(entry: TocEntry) {
  const path = entry.section.path_full;
  if (tocState.value.summaries[path]) {
    delete tocState.value.summaries[path];
  } else {
    tocState.value.summaries[path] = true;
  }
  saveState();
}

const depthByPath = computed(
  () => new Map(allEntries.value.map(e => [e.section.path_full, e.depth]))
);

const maxDepth = computed(
  () => allEntries.value.reduce((max, e) => Math.max(max, e.depth), 0)
);

function depthOf(pathFull: string): number | undefined {
  return depthByPath.value.get(pathFull);
}

// The threshold and the overrides move together, and the rules for which way each may
// move live in utils/tocExpansion.ts. The four buttons are all the same two operations:
// expand or collapse from a given level, "all" being the outermost level either way.
function applyExpansion(next: TocExpansion) {
  tocState.value.depth = next.depth;
  tocState.value.overrides = next.overrides;
  saveState();
}

function expandThroughDepth(depth: number) {
  applyExpansion(expandThrough(tocState.value, depthOf, depth));
}

function collapseFromDepth(depth: number) {
  applyExpansion(collapseFrom(tocState.value, depthOf, depth));
}

function expandAll() {
  expandThroughDepth(maxDepth.value);
}

function collapseAll() {
  collapseFromDepth(0);
}

function completedFor(section: Section): PMCompleted | undefined {
  return section.info?.processing_manifest?.completed;
}

function isEssentialsOk(section: Section) {
  const completed = section.info?.processing_manifest?.completed?.essentials || [];
  return completed.includes('digest') && completed.includes('outline');
}

// A facet owes this section whatever its applications imply: clustered contexts for a
// content-level application, section_one/few/many results for a section-level one. Both
// have to be in before the facet counts as done here.
function isFindingsOk(section: Section) {
  return allFacetsOk(completedFor(section));
}

function userBadgeText(section: Section) {
  const essOk = isEssentialsOk(section);
  const findOk = isFindingsOk(section);
  if (essOk && findOk) return 'E+F';
  if (essOk) return 'E';
  if (findOk) return 'F';
  return '-';
}

function userBadgeClass(section: Section) {
  const essOk = isEssentialsOk(section);
  const findOk = isFindingsOk(section);
  if (essOk && findOk) return 'toc__badge--pm-user-ok';
  return 'toc__badge--pm-user';
}

function getAdminPmItems(section: Section) {
  const completed = completedFor(section);
  const items: { label: string, state: FacetState }[] = [
    { label: 'D', state: completed?.essentials?.includes('digest') ? 'complete' : 'none' },
    { label: 'O', state: completed?.essentials?.includes('outline') ? 'complete' : 'none' }
  ];
  // One letter per facet, amber when only part of what it owes has arrived.
  for (const exp of expectations.value) {
    items.push({
      label: exp.facet.machine_name_singular.charAt(0).toUpperCase(),
      state: facetState(completed, exp)
    });
  }
  return items;
}

function pmLetterClass(state: FacetState) {
  if (state === 'complete') return 'toc__pm-letter--success';
  if (state === 'partial') return 'toc__pm-letter--warning';
  return 'toc__pm-letter--danger';
}

function isEssentialCompleted(section: Section, key: string) {
  return section.info?.processing_manifest?.completed?.essentials?.includes(key);
}

function formatLog(log: any) {
  const date = new Date(log.when).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
  const notes = Object.entries(log.notes || {}).map(([k, v]) => `${k}: ${v}`).join(', ');
  const errors = (log.errors || []).join(', ');
  return `[${date}] ${notes}${errors ? ' ERR: ' + errors : ''}`;
}

defineExpose({
  expandAll,
  collapseAll,
  expandThroughDepth,
  collapseFromDepth
});

function getConversationHref(ref: ConversationRef) {
  return router.resolve({
    path: `/study/${props.machineName}/workspace/conversation/${ref.of_conversation}`,
    query: { ref: ref.id }
  }).href;
}

function getQuestionAnswerHref(ref: QuestionAnswerRef) {
  return router.resolve({
    path: `/study/${props.machineName}/workspace/question_answer/${ref.of_questionanswer}`,
    query: { ref: ref.id }
  }).href;
}

function getStudyNoteHref(ref: StudyNoteRef) {
  return router.resolve({
    path: `/study/${props.machineName}/workspace/studynote/${ref.of_studynote}`,
    query: { ref: ref.id }
  }).href;
}

async function showConversation(ref: ConversationRef, event?: MouseEvent) {
  if (event && (event.shiftKey || event.ctrlKey || event.metaKey || event.button === 1)) {
    // Let browser handle opening the link in a new tab/window
    return;
  }
  
  event?.preventDefault(); // Prevent opening the href for normal clicks
  isDialogOpen.value = true;
  await loadItem('conversation', ref.of_conversation, ref.id);
}

async function showQuestionAnswer(ref: QuestionAnswerRef, event?: MouseEvent) {
  if (event && (event.shiftKey || event.ctrlKey || event.metaKey || event.button === 1)) {
    // Let browser handle opening the link in a new tab/window
    return;
  }
  
  event?.preventDefault(); // Prevent opening the href for normal clicks
  isDialogOpen.value = true;
  await loadItem('question_answer', ref.of_questionanswer, ref.id);
}

async function showStudyNote(ref: StudyNoteRef, event?: MouseEvent) {
  if (event && (event.shiftKey || event.ctrlKey || event.metaKey || event.button === 1)) {
    // Let browser handle opening the link in a new tab/window
    return;
  }
  
  event?.preventDefault(); // Prevent opening the href for normal clicks
  isDialogOpen.value = true;
  await loadItem('studynote', ref.of_studynote, ref.id);
}

function isVisible(entry: TocEntry): boolean {
  if (entry.isAncestor) return true;
  const parts = entry.section.path_full.split('.');
  // Check from the first level after book ID
  for (let i = 2; i < parts.length; i++) {
    const parentPath = parts.slice(0, i).join('.');
    if (isCollapsed(parentPath)) return false;
  }
  return true;
}

function handleTitleUpdated(newTitle: string) {
  if (!data.value || !type.value) return;

  // 1. Update the active item data so the dialog reflects the change immediately
  data.value.title = newTitle;

  // 2. Find and update the title in the collections
  const itemId = data.value.id;
  const itemType = type.value;

  // 2a. Update book-level items
  if (itemType === 'conversation' && activeBook.value?.conversations) {
    const ref = activeBook.value.conversations.find(c => c.of_conversation === itemId);
    if (ref) ref.title = newTitle;
  } else if (itemType === 'question_answer' && activeBook.value?.question_answers) {
    const ref = activeBook.value.question_answers.find(qa => qa.of_questionanswer === itemId);
    if (ref) ref.title = newTitle;
  } else if (itemType === 'studynote' && activeBook.value?.studynotes) {
    const ref = activeBook.value.studynotes.find(n => n.of_studynote === itemId);
    if (ref) ref.title = newTitle;
  }

  // 2b. Update section-level items in flows tree
  const updateTitleInTree = (sections: Section[]) => {
    for (const section of sections) {
      if (itemType === 'conversation' && section.conversations) {
        const ref = section.conversations.find(c => c.of_conversation === itemId);
        if (ref) ref.title = newTitle;
      } else if (itemType === 'question_answer' && section.question_answers) {
        const ref = section.question_answers.find(qa => qa.of_questionanswer === itemId);
        if (ref) ref.title = newTitle;
      } else if (itemType === 'studynote' && section.studynotes) {
        const ref = section.studynotes.find(n => n.of_studynote === itemId);
        if (ref) ref.title = newTitle;
      }
      if (section.subsections?.length) {
        updateTitleInTree(section.subsections);
      }
    }
  };

  activeStructure.value?.flows.forEach(flow => {
    if (flow.tree) {
      updateTitleInTree([flow.tree]);
    }
  });
}

function handlePinUpdated(isPinned: boolean) {
  if (!data.value || !type.value || !linkingRef.value) return;

  // 1. Update the linking ref status
  linkingRef.value.is_pinned = isPinned;

  // 2. Update the reference inside the data object if it exists
  const itemType = type.value;
  const refId = linkingRef.value.id;

  if ((data.value as any).references) {
    const ref = (data.value as any).references.find((r: any) => r.id === refId);
    if (ref) ref.is_pinned = isPinned;
  }

  // 3. Find and update the pin status in the collections

  // 3a. Update book-level collections
  if (itemType === 'conversation' && activeBook.value?.conversations) {
    const ref = activeBook.value.conversations.find(c => c.id === refId);
    if (ref) ref.is_pinned = isPinned;
  } else if (itemType === 'question_answer' && activeBook.value?.question_answers) {
    const ref = activeBook.value.question_answers.find(qa => qa.id === refId);
    if (ref) ref.is_pinned = isPinned;
  } else if (itemType === 'studynote' && activeBook.value?.studynotes) {
    const ref = activeBook.value.studynotes.find(n => n.id === refId);
    if (ref) ref.is_pinned = isPinned;
  }

  // 3b. Update section-level items in flows tree
  const updatePinInTree = (sections: Section[]) => {
    for (const section of sections) {
      if (itemType === 'conversation' && section.conversations) {
        const ref = section.conversations.find(c => c.id === refId);
        if (ref) ref.is_pinned = isPinned;
      } else if (itemType === 'question_answer' && section.question_answers) {
        const ref = section.question_answers.find(qa => qa.id === refId);
        if (ref) ref.is_pinned = isPinned;
      } else if (itemType === 'studynote' && section.studynotes) {
        const ref = section.studynotes.find(n => n.id === refId);
        if (ref) ref.is_pinned = isPinned;
      }
      if (section.subsections?.length) {
        updatePinInTree(section.subsections);
      }
    }
  };

  activeStructure.value?.flows.forEach(flow => {
    if (flow.tree) {
      updatePinInTree([flow.tree]);
    }
  });
}

function handleNoteUpdated(payload: { field: 'question_note' | 'answer_note', value: string | null }) {
  if (!data.value || type.value !== 'question_answer') return;
  (data.value as QuestionAnswer)[payload.field] = payload.value;
}

function handleTurnNoteUpdated(payload: { turnId: number, field: 'question_note' | 'answer_note' | 'question_summary' | 'answer_summary', value: string | null }) {
  if (!data.value || type.value !== 'conversation') return;
  const turn = (data.value as Conversation).turns?.find(t => t.id === payload.turnId);
  if (turn) {
    turn[payload.field] = payload.value;
  }
}

function handleTurnAdded(newTurn: ConversationTurn) {
  if (!data.value || type.value !== 'conversation') return;
  const conv = data.value as Conversation;
  if (!conv.turns) {
    conv.turns = [];
  }
  conv.turns.push(newTurn);
}

function handleContentUpdated(newContent: string) {
  if (!data.value || type.value !== 'studynote') return;
  (data.value as StudyNote).content_md = newContent;
}
</script>

<style scoped>
.toc-wrapper {
  margin-bottom: 2rem;
}

.toc {
  padding: 0.5rem 0;
}

.toc__row {
  display: grid;
  grid-template-columns: 4.5rem 3.5rem 1.5rem 2fr 5rem 2fr;
  align-items: center;
  column-gap: 0.5rem;
  padding: 0.05rem 0.5rem;
  transition: background 0.1s;
  user-select: none;
}

.toc--staff .toc__row {
  grid-template-columns: 4.5rem 7rem 1.5rem 2fr 5rem 2fr;
}

.toc--hide-discussions .toc__row {
  grid-template-columns: 4.5rem 3.5rem 1.5rem 2fr 5rem;
}

.toc--staff.toc--hide-discussions .toc__row {
  grid-template-columns: 4.5rem 7rem 1.5rem 2fr 5rem;
}

.toc__row:hover {
  background: var(--color-bg-muted);
}

.toc__row--book-level {
  border-bottom: 1px solid var(--color-border);
  margin-bottom: 0.5rem;
  background: var(--color-bg-muted);
}

.toc__row--book-level .toc__book-icon {
  grid-column: 3;
}

.toc__row--book-level .toc__title {
  grid-column: 4;
}

.toc__row--book-level .toc__badges {
  grid-column: 6;
}

.toc__book-icon {
  color: var(--color-text-muted);
  font-size: 1rem;
}

.toc__row--ancestor {
  color: var(--color-text-muted);
  opacity: 0.8;
}

.toc__row--selected {
  background-color: var(--color-bg-selected);
  color: white;
  font-weight: 500;
}

[data-theme="dark"] .toc__row--selected {
  background-color: var(--color-bg-selected);
  color: var(--color-text);
}

.toc__row--descendant {
  color: var(--color-text-muted);
  opacity: 0.8;
}

.toc__title--selectable {
  cursor: pointer;
}

.toc__title--selectable:hover {
  color: var(--color-accent);
  text-decoration: underline;
}

.toc__row--depth-0 {
  font-size: 1rem;
  font-weight: 600;
}

.toc__row--depth-1 {
  font-size: 0.9375rem;
  font-weight: 400;
}

.toc__row--depth-2 {
  font-size: 0.85rem;
}

.toc__row--depth-3 {
  font-size: 0.80rem;
}

.toc__row--depth-4 {
  font-size: 0.75rem;
}

.toc__row--depth-5 {
  font-size: 0.7rem;
  color: var(--color-text-muted);
}

.toc__row--depth-1 .toc__title { padding-left: 1.5rem; }
.toc__row--depth-2 .toc__title { padding-left: 3rem; }
.toc__row--depth-3 .toc__title { padding-left: 4.5rem; }
.toc__row--depth-4 .toc__title { padding-left: 6rem; }
.toc__row--depth-5 .toc__title { padding-left: 7.5rem; }

.toc__title {
  text-decoration: none;
  color: inherit;
  min-width: 0;
}

.toc__title:hover {
  text-decoration: underline;
}

.toc__pages {
  font-size: 0.75rem;
  color: var(--color-text-muted);
  text-align: right;
  white-space: nowrap;
}

.toc__chevron {
  font-size: 0.75em;
  color: var(--color-text-dimmed);
  cursor: pointer;
}

.toc__chevron-spacer {
  display: inline-block;
  width: 0.75em;
}

.toc__badge {
  display: inline-block;
  padding: 0.1em 0.45em;
  border-radius: 999px;
  font-size: 0.6875rem;
  font-weight: 500;
  font-family: var(--sl-font-sans);
  line-height: 1.35;
  white-space: nowrap;
  text-align: center;
  cursor: pointer;
  text-decoration: none;
}

.toc__badge--id {
  background: var(--color-bg-muted);
  color: var(--color-text-muted);
}

.toc__badge--qa {
  background: var(--sl-color-success-100);
  color: var(--sl-color-success-700);
}

[data-theme="dark"] .toc__badge--qa {
  background: var(--sl-color-success-950);
  color: var(--sl-color-success-200);
}

.toc__badge--conversation {
  background: var(--sl-color-primary-100);
  color: var(--sl-color-primary-700);
}

[data-theme="dark"] .toc__badge--conversation {
  background: var(--sl-color-primary-950);
  color: var(--sl-color-primary-200);
}

.toc__badge--studynote {
  background: var(--sl-color-warning-100);
  color: var(--sl-color-warning-700);
}

[data-theme="dark"] .toc__badge--studynote {
  background: var(--sl-color-warning-950);
  color: var(--sl-color-warning-200);
}

.toc__badge--unpinned {
  background: var(--color-bg-muted);
  color: var(--color-text-dimmed);
  padding: 0.1em 0.25em;
}

.toc__badge--pm {
  width: 3.5rem;
  padding: 0.1em 0;
  border: 1px solid transparent;
  font-size: 0.6rem;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 0.1rem;
}

.toc__badge--pm-user {
  background: transparent;
  border-color: var(--sl-color-neutral-300);
  color: var(--sl-color-neutral-500);
}

[data-theme="dark"] .toc__badge--pm-user {
  border-color: var(--sl-color-neutral-700);
  color: var(--sl-color-neutral-400);
}

.toc__badge--pm-user-ok {
  background: transparent;
  border-color: var(--sl-color-success-500);
  color: var(--sl-color-success-600);
}

[data-theme="dark"] .toc__badge--pm-user-ok {
  border-color: var(--sl-color-success-700);
  color: var(--sl-color-success-400);
}

.toc__badge--pm-admin {
  width: 7rem;
  background: var(--sl-color-neutral-100);
  color: var(--sl-color-neutral-600);
}

[data-theme="dark"] .toc__badge--pm-admin {
  background: var(--sl-color-neutral-900);
  color: var(--sl-color-neutral-400);
}

.toc__pm-letter {
  font-weight: 700;
}

.toc__pm-letter--success {
  color: var(--sl-color-success-600);
}

.toc__pm-letter--warning {
  color: var(--sl-color-warning-600);
}

.toc__pm-letter--danger {
  color: var(--sl-color-danger-600);
}

.toc__badges {
  display: flex;
  flex-wrap: wrap;
  gap: 0.25rem;
}

.pm-tooltip {
  display: flex;
  flex-direction: column;
  gap: 0.25rem;
  padding: 0.1rem 0;
  max-width: 400px;
}

.pm-tooltip__group {
  display: flex;
  flex-wrap: wrap;
  gap: 0.4rem;
  align-items: center;
  line-height: 1.2;
}

.pm-tooltip__group-label {
  color: var(--sl-color-neutral-500);
  font-size: 0.6rem;
  text-transform: uppercase;
  letter-spacing: 0.05em;
  margin-right: 0.2rem;
  font-weight: 600;
}

.pm-tooltip__item {
  font-size: 0.7rem;
}

.pm-tooltip__item--dimmed {
  color: var(--sl-color-neutral-400);
  opacity: 0.4;
}

.pm-tooltip__log {
  border-top: 1px solid var(--sl-color-neutral-700);
  padding-top: 0.25rem;
  margin-top: 0.15rem;
}

.pm-tooltip__log-entry {
  font-size: 0.6rem;
  color: var(--sl-color-neutral-400);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  font-family: var(--sl-font-mono);
  line-height: 1.4;
}
</style>
<template>
  <div class="book-study">
    <p v-if="loading" class="book-study__status">Loading…</p>
    <p v-else-if="error" class="book-study__status book-study__status--error">{{ error }}</p>
    <template v-else-if="book">
      <Teleport to=".nav-mid-title-portal">
        <header class="book-study__header">
          <router-link :to="`/study/${machineName}`" class="book-study__title-link">
            <div class="book-study__title">{{ book.book.title }}</div>
          </router-link>
          <span v-if="author" class="book-study__author">{{ author.full_name }}</span>
        </header>
      </Teleport>

      <sl-split-panel
          v-if="isStaff"
          :position="infoPosition"
          :snap="infoSnap"
          @sl-reposition="onInfoReposition"
          class="admin-split-panel admin-split-panel--outer"
      >

        <!-- Always rendered, collapsed or not: a Teleport target selector has to resolve. -->
        <div slot="start" class="admin-info-portal" :class="{ 'admin-portal--collapsed': !infoOpen }">
          <!-- Admin jobs teleported here -->
        </div>

        <sl-split-panel
            slot="end"
            :position="toolsPosition"
            :snap="toolsSnap"
            @sl-reposition="onToolsReposition"
            class="admin-split-panel admin-split-panel--inner"
        >
          <!-- Toolbar + book or section (staff) -->
          <div slot="start" class="admin-split-panel__content">
            <template v-if="!isSectionActive">
              <div class="book-study__toolbar">
                <div class="toolbar-infoleft">
                  <AdminPanelToggle side="start" :open="infoOpen" @toggle="toggleInfoPane" />
                </div>
                <div class="tools-left" />
                <div class="tools-mid">
                  <sl-button-group>
                    <sl-tooltip content="Expand All">
                      <sl-icon-button name="arrows-expand" label="Expand All" @click="tocRef?.expandAll()"></sl-icon-button>
                    </sl-tooltip>
                    <sl-tooltip content="Collapse All">
                      <sl-icon-button name="arrows-collapse" label="Collapse All" @click="tocRef?.collapseAll()"></sl-icon-button>
                    </sl-tooltip>
                  </sl-button-group>

                  <sl-divider vertical></sl-divider>

                  <div class="depth-control">
                    <sl-input
                      type="number"
                      size="small"
                      v-model.number="depthLevel"
                      min="0"
                      max="9"
                      class="depth-input"
                    ></sl-input>
                    <sl-button-group>
                      <sl-button size="small" @click="tocRef?.expandThroughDepth(depthLevel)">
                        Expand 0..{{ depthLevel }}
                      </sl-button>
                      <sl-button size="small" @click="tocRef?.collapseFromDepth(collapseFromLevel)">
                        Collapse {{ collapseFromLevel }}..max
                      </sl-button>
                    </sl-button-group>
                  </div>
                </div>
                <div class="tools-right" />
                <div class="toolbar-inforight">
                  <AdminPanelToggle side="end" :open="toolsOpen" @toggle="toggleToolsPane" />
                </div>
              </div>

              <TableOfContents ref="tocRef" :book-structure="book" :machineName="machineName"/>
            </template>
            <template v-else-if="isSectionActive">
              <router-view v-slot="{ Component }">
                <component :is="Component" :book-structure="book"/>
              </router-view>
            </template>
          </div>

          <div slot="end" class="admin-tools-portal" :class="{ 'admin-portal--collapsed': !toolsOpen }">
            <!-- Admin tools teleported here -->
          </div>
        </sl-split-panel>

      </sl-split-panel>

      <template v-else>

        <!-- Toolbar + book or section (non-staff) -->
        <template v-if="!isSectionActive">
          <div class="book-study__toolbar">
            <div class="toolbar-infoleft" />
            <div class="tools-left" />
            <div class="tools-mid">
              <sl-button-group>
                <sl-tooltip content="Expand All">
                  <sl-icon-button name="arrows-expand" label="Expand All" @click="tocRef?.expandAll()"></sl-icon-button>
                </sl-tooltip>
                <sl-tooltip content="Collapse All">
                  <sl-icon-button name="arrows-collapse" label="Collapse All" @click="tocRef?.collapseAll()"></sl-icon-button>
                </sl-tooltip>
              </sl-button-group>

              <sl-divider vertical></sl-divider>

              <div class="depth-control">
                <sl-input
                  type="number"
                  size="small"
                  v-model.number="depthLevel"
                  min="0"
                  max="9"
                  class="depth-input"
                ></sl-input>
                <sl-button-group>
                  <sl-button size="small" @click="tocRef?.expandThroughDepth(depthLevel)">
                    Expand 0..{{ depthLevel }}
                  </sl-button>
                  <sl-button size="small" @click="tocRef?.collapseFromDepth(collapseFromLevel)">
                    Collapse {{ collapseFromLevel }}..max
                  </sl-button>
                </sl-button-group>
              </div>
            </div>
            <div class="tools-right" />
            <div class="toolbar-inforight" />
          </div>

          <TableOfContents ref="tocRef" :book-structure="book" :machineName="machineName"/>
        </template>

        <template v-else-if="isSectionActive">
          <router-view v-slot="{ Component }">
            <component :is="Component" :book-structure="book"/>
          </router-view>
        </template>
        
      </template>

    </template>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue';
import { useRoute } from 'vue-router';
import { useAuth } from '../composables/useAuth';
import { apiFetch } from '../api';
import type { BookStructure } from '../types/library';
import { useLibraryStore } from '../stores/library';
import TableOfContents from './TableOfContents.vue';
import AdminPanelToggle from './admin/AdminPanelToggle.vue';
import { useAdminPanels } from '../composables/useAdminPanels';
import {useHead} from "@unhead/vue";

const props = defineProps<{ machineName: string }>();

const route = useRoute();
const isSectionActive = computed(() => !!route.params.path_full);

const store = useLibraryStore();
const { isStaff } = useAuth();

// The admin panes start collapsed: the usual work in a book or section is not administration.
// The dividers stay live either way, parked against the edge while a pane is shut.
const {
  infoOpen,
  toolsOpen,
  infoPosition,
  toolsPosition,
  infoSnap,
  toolsSnap,
  toggleInfo: toggleInfoPane,
  toggleTools: toggleToolsPane,
  onInfoReposition,
  onToolsReposition,
} = useAdminPanels();

const book = ref<BookStructure | null>(null);
const author = computed(() => store.getAuthorById(book.value?.book.by_author ?? null));
const loading = ref(true);
const error = ref('');
const pageTitle = computed(() => `${book.value?.book.abbrev ?? props.machineName} | ${author.value?.abbrev ?? ''}`);

const depthLevel = ref(1);

// The collapse button starts one level below the expand button's range, so the two are
// complements rather than overlapping at the chosen level. Pressing both in turn then
// leaves the plain "everything to this depth" view the single old button gave, while
// pressing either alone still only opens, or only shuts.
const collapseFromLevel = computed(() => depthLevel.value + 1);
const tocRef = ref<InstanceType<typeof TableOfContents> | null>(null);

useHead({
  title: pageTitle
});

onMounted(async () => {
  try {
    // Ensure authors are loaded (cached in store)
    const authorsPromise = store.fetchAuthors();

    // Fetch book structure
    const bookRes = await apiFetch(`/testbooks/api/v1/book/${props.machineName}/structure/?tree_depth=5&qas=1&conversations=1&studynotes=1&ref_title=1&pageinfo=1&path_coded=1&pm=1`);
    if (!bookRes.ok) throw new Error(`Book: HTTP ${bookRes.status}`);

    const [_, bookData] = await Promise.all([authorsPromise, bookRes.json()]);
    book.value = bookData;
  } catch (e) {
    error.value = e instanceof Error ? e.message : 'Failed to load book';
  } finally {
    loading.value = false;
  }
});
</script>

<style scoped>
.book-study {
  display: flex;
  flex-direction: column;
  height: 100%;
  padding: 0.5rem 1rem;
}

.admin-split-panel {
  height: 100%;
  --divider-width: 4px;
}

.admin-split-panel--inner {
  --divider-width: 4px;
}

.admin-split-panel__content {
  height: 100%;
  overflow-y: auto;
  padding: 0 1rem;
}

.admin-info-portal {
  height: 100%;
  overflow-y: auto;
  padding: 1rem;
  background: var(--color-bg);
  border-right: 1px solid var(--sl-color-neutral-200);
}

.admin-tools-portal {
  height: 100%;
  overflow-y: auto;
  padding: 1rem;
  background: var(--color-bg);
  border-left: 1px solid var(--sl-color-neutral-200);
}

/*
 * A zero-width pane is not enough on its own: the scroll gutter, the padding and the
 * border all survive it, which is what made the pane look broken below ~70px. Clipping
 * and zeroing them hides the pane completely while leaving its divider in place.
 *
 * Last of the three on purpose - it carries no more specificity than the two rules it
 * overrides, so only source order makes it win.
 */
.admin-portal--collapsed {
  overflow: hidden;
  padding: 0;
  border-right-width: 0;
  border-left-width: 0;
}

.book-study__toolbar {
  position: sticky;
  top: -0.5rem;
  z-index: 100;
  background: var(--color-bg);
  padding: 0.25rem 0;
  margin-bottom: 1rem;
  display: grid;
  grid-template-columns: 80px 1fr 4fr 1fr 80px;
  grid-template-areas: "infoleft summary content entities inforight";
  align-items: center;

  gap: 0.5rem;
  border-bottom: 1px solid var(--color-border);
}

.book-study__toolbar sl-divider {
  height: 1.5rem;
  --spacing: 0.5rem;
}

.book-study__toolbar sl-icon-button {
  font-size: 1.1rem;
}

.toolbar-infoleft {
  grid-area: infoleft;
  display: flex;
  align-items: center;
  justify-content: flex-start;
}

.book-study__toolbar .tools-left {
  grid-area: summary;
  justify-self: start;
}

.book-study__toolbar .tools-mid {
  grid-area: content;
  display: flex;
  justify-content: space-between;
  align-items: center;
  width: 100%;
}

.book-study__toolbar .tools-right {
  grid-area: entities;
  display: flex;
  justify-content: space-between;
  justify-self: end;
  gap: 0.5rem;
}

.toolbar-inforight {
  grid-area: inforight;
  display: flex;
  align-items: center;
  justify-content: flex-end;
}

.depth-control {
  display: flex;
  align-items: center;
  gap: 0.5rem;
}

.depth-input {
  width: 60px;
}

/* Two fixed rows, shared with each level of the section trail (SectionTrail.vue), so
   that the book's title sits on the same line as the trail's titles and the author on
   the same line as the sibling strips. The row heights do that work, not the font
   sizes: the book is deliberately set larger than the trail. */
.book-study__header {
  max-width: 18rem;
  overflow: hidden;
  padding: 0 1rem;
  display: grid;
  grid-template-rows: var(--nav-block-row1) var(--nav-block-row2);
  align-items: center;
  align-content: center;
  border-right: 1px solid var(--color-border);
}

.book-study__title-link {
  text-decoration: none;
  /* A grid item defaults to min-width: auto, which would let a long title push past
     the block instead of ellipsizing inside it. */
  min-width: 0;
  overflow: hidden;
}

.book-study__title {
  margin: 0;
  font-size: 1rem;
  font-weight: 400;
  line-height: 1;
  color: var(--color-text-muted);
  overflow: hidden;
  text-overflow: ellipsis;
}

.book-study__title-link:hover .book-study__title {
  color: var(--sl-color-primary-600);
}

.book-study__author {
  margin: 0;
  font-size: 0.8rem;
  font-weight: 300;
  line-height: 1;
  color: var(--color-text-muted);
  overflow: hidden;
  text-overflow: ellipsis;
}

.book-study__status {
  padding: 2rem;
  color: var(--color-text-muted);
}

.book-study__status--error {
  color: var(--sl-color-danger-600, #dc2626);
}
</style>

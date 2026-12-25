<template>
  <div class="prose-summary">
    <h5 v-if="title" class="prose-summary__title">{{ title }}</h5>
    <!-- eslint-disable-next-line vue/no-v-html -- renderMarkdown sanitizes; see utils/renderMarkdown.ts -->
    <div class="prose-summary__body" v-html="html"></div>
  </div>
</template>

<script setup lang="ts">
import { computed } from 'vue';
import { renderMarkdown } from '../../utils/renderMarkdown';

/**
 * A digest's longer prose, shown in a DescriptorPopup card.
 *
 * Not a descriptor in the DESCRIPTOR_REGISTRY sense - no facet render method
 * selects it - but it lives here because it is the same kind of thing: the body
 * of a card opened from a pill.
 */
const props = defineProps<{
  title?: string;
  text: string;
  /**
   * Single newline becomes a line break. A fact about the source, not a house
   * style: a pass that writes in wrapped lines needs it, prose written in
   * paragraphs does not. See RenderMarkdownOptions.
   */
  breaks?: boolean;
}>();

const html = computed(() => renderMarkdown(props.text, { breaks: props.breaks }));
</script>

<style scoped>
.prose-summary {
  display: flex;
  flex-direction: column;
  gap: 0.25rem;
}

.prose-summary__title {
  margin: 0;
  font-size: 0.95rem;
  font-weight: 600;
  color: var(--color-text);
  line-height: 1.3;
}

.prose-summary__body {
  font-size: 0.85rem;
  line-height: 1.6;
  color: var(--color-text);
}

.prose-summary__body :deep(p),
.prose-summary__body :deep(ul),
.prose-summary__body :deep(ol) {
  margin: 0 0 0.7rem 0;
}

.prose-summary__body :deep(ul),
.prose-summary__body :deep(ol) {
  padding-left: 1.2rem;
}

.prose-summary__body :deep(li) {
  margin-bottom: 0.2rem;
}

.prose-summary__body :deep(h1),
.prose-summary__body :deep(h2),
.prose-summary__body :deep(h3),
.prose-summary__body :deep(h4),
.prose-summary__body :deep(h5),
.prose-summary__body :deep(h6) {
  margin: 0.8rem 0 0.35rem 0;
  font-size: 0.9rem;
  font-weight: 600;
  line-height: 1.3;
}

.prose-summary__body :deep(> *:first-child) {
  margin-top: 0;
}

.prose-summary__body :deep(> *:last-child) {
  margin-bottom: 0;
}

.prose-summary__body :deep(code) {
  font-size: 0.8rem;
}
</style>

<template>
  <div class="name-role-text">
    <h5 v-if="name_role_text.name" class="name-role-text__name">{{ name_role_text.name }}</h5>
    <div v-if="name_role_text.role" class="name-role-text__role">{{ name_role_text.role }}</div>
    <div v-if="hasQuoteRule" class="name-role-text__divider"></div>
    <blockquote v-if="name_role_text.quote" class="name-role-text__quote">{{ name_role_text.quote }}</blockquote>
    <div v-if="hasBody" class="name-role-text__divider"></div>
    <p v-if="name_role_text.full_description" class="name-role-text__prose">{{ name_role_text.full_description }}</p>
  </div>
</template>

<script setup lang="ts">
import { computed } from 'vue';
import type { NameRoleText } from '../../types/library';

const props = defineProps<{
  name_role_text: NameRoleText;
}>();

// A rule earns its place only with something on both sides of it, so a card never
// opens on a rule and never ends with one. The quote's rule needs the header above
// it; the prose's needs the header or the quote.
const hasQuoteRule = computed(() =>
  !!props.name_role_text.quote &&
  !!(props.name_role_text.name || props.name_role_text.role)
);

const hasBody = computed(() =>
  !!props.name_role_text.full_description &&
  !!(props.name_role_text.name || props.name_role_text.role || props.name_role_text.quote)
);
</script>

<style scoped>
.name-role-text {
  display: flex;
  flex-direction: column;
  gap: 0.25rem;
}

.name-role-text__name {
  margin: 0;
  font-size: 0.95rem;
  font-weight: 600;
  color: var(--color-text);
  line-height: 1.3;
}

.name-role-text__role {
  font-size: 0.8rem;
  color: var(--color-text-muted);
  font-style: italic;
}

.name-role-text__divider {
  margin: 0.4rem 0 0.1rem 0;
  border-top: 1px solid var(--sl-panel-border-color);
}

/*
 * No left rule here: with the divider directly above it, two rules at right angles
 * read as a half-drawn box. A hanging quotation mark marks the quote instead; it sits
 * in the padding, so a quote running to several lines keeps one straight left edge.
 */
.name-role-text__quote {
  position: relative;
  margin: 0;
  padding-left: 1.1rem;
  font-size: 0.85rem;
  line-height: 1.5;
  font-style: italic;
  color: var(--color-text-muted);
}

.name-role-text__quote::before {
  content: '\201C';
  position: absolute;
  left: 0;
  top: -0.1rem;
  font-size: 1.5rem;
  line-height: 1;
  font-style: normal;
  color: var(--color-text-muted);
  opacity: 0.55;
}

.name-role-text__prose {
  margin: 0;
  font-size: 0.85rem;
  line-height: 1.55;
  color: var(--color-text);
  white-space: pre-wrap;
}
</style>

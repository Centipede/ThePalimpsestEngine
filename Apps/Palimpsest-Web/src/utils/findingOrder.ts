import type { FacetQuery } from '../types/library';

/**
 * Orders the entries of a findings bucket (`section_one` / `section_few` / ...) by
 * facet id, lowest first.
 *
 * The buckets arrive as JSON objects keyed by `machine_name_plural`, so their
 * iteration order is a serialisation accident. Facet id is this project's stand-in
 * for a real facet order; the same sort is spelled out at SectionFindings.vue's
 * `sortedFacets` and in admin/section/SectionAdminInfoPanel.vue's `buildBadges`.
 * When FacetQuery gains an explicit `order_key` (today it exists only on FacetBrief
 * in types/identityMatches.ts), this function is the one place to change.
 *
 * The lookup is injected rather than taken from the facets store, following
 * utils/bookFacets.ts, so the ordering is testable without a Pinia instance.
 */
export function facetOrderedEntries<T>(
  bucket: Record<string, T[]> | null | undefined,
  getFacetByPluralName: (name: string) => FacetQuery | undefined
): [string, T[]][] {
  // MAX_SAFE_INTEGER rather than Infinity: `Infinity - Infinity` is NaN, which would
  // make the comparator incoherent as soon as two facets are unresolved. An
  // unresolved facet sorts last rather than vanishing - the findings are real and
  // worth showing even while the facet list is still in flight - and ties fall back
  // to the bucket key so the order cannot depend on the sort implementation.
  const rank = (name: string) =>
    getFacetByPluralName(name)?.id ?? Number.MAX_SAFE_INTEGER;

  return Object.entries(bucket ?? {})
    .sort(([a], [b]) => rank(a) - rank(b) || a.localeCompare(b));
}

/**
 * Orders findings by display name. Same collator as SectionFindings.vue's local
 * `byName`: case-insensitive, and numeric so "Chapter 2" precedes "Chapter 10".
 */
export const byFindingName = (a: { name: string }, b: { name: string }) =>
  a.name.localeCompare(b.name, undefined, { sensitivity: 'base', numeric: true });

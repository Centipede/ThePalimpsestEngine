/**
 * The two depth buttons of the table of contents, one level at a time.
 *
 * The TOC keeps expansion as one depth threshold plus a sparse map of exceptions: a
 * section is collapsed by default when its own depth >= the threshold, and `overrides`
 * records the sections the reader has since opened or closed by hand. Depth is 0-based,
 * so a top-level section is level 0.
 *
 * What the buttons need is one-directional: "Expand 0..N" may never close anything, and
 * "Collapse N..max" may never open anything. Setting the threshold cannot do that, since
 * one threshold describes both ends of the tree at once - putting it at N+1 opens levels
 * 0..N but also shuts everything below N, which is exactly the complaint. But a *move* of
 * the threshold is harmless in one direction each:
 *
 *   - Raising it to N+1 opens levels 0..N. Levels N+1 and below already defaulted to
 *     collapsed under any threshold that low, so nothing open closes.
 *   - Lowering it to N shuts levels N and below. Levels above N keep defaulting to
 *     expanded, so nothing closed opens.
 *
 * So each button clamps the threshold rather than setting it, and then drops only those
 * exceptions the new default already states. Exceptions outside the button's own range
 * survive untouched, which is what preserves the reader's hand-made choices; dropping the
 * ones inside it keeps the map from growing a key per section.
 */

export interface TocExpansion {
  /** Levels expanded by default: a section is collapsed when its depth >= this. */
  depth: number;
  /** path_full -> isCollapsed, for the sections that deviate from that default. */
  overrides: Record<string, boolean>;
}

/** Depth of the section at `pathFull`, or undefined if the tree has no such section. */
export type DepthLookup = (pathFull: string) => number | undefined;

/**
 * The toolbar's number field is bound with `v-model.number`, which hands out NaN for an
 * empty field - and NaN loses every comparison, so an unguarded threshold of NaN reads as
 * "nothing is collapsed" and silently opens the whole book.
 */
function requestedLevel(level: number): number | null {
  if (!Number.isFinite(level)) return null;
  return Math.max(0, Math.trunc(level));
}

function pruneOverrides(
  overrides: Record<string, boolean>,
  depthOf: DepthLookup,
  covered: (depth: number) => boolean,
): Record<string, boolean> {
  const kept: Record<string, boolean> = {};
  for (const [pathFull, collapsed] of Object.entries(overrides)) {
    const depth = depthOf(pathFull);
    // A key whose depth is unknown belongs to no section of the current tree - left
    // in place, because isCollapsed() still honours it should that section return.
    if (depth !== undefined && covered(depth)) continue;
    kept[pathFull] = collapsed;
  }
  return kept;
}

/** Expands every section at levels 0..level, inclusive. Collapses nothing. */
export function expandThroughDepth(
  state: TocExpansion,
  depthOf: DepthLookup,
  level: number,
): TocExpansion {
  const target = requestedLevel(level);
  if (target === null) return state;
  return {
    depth: Math.max(state.depth, target + 1),
    // Everything at 0..target is open now and the threshold says so by itself.
    overrides: pruneOverrides(state.overrides, depthOf, depth => depth <= target),
  };
}

/** Collapses every section at levels level..max, inclusive. Expands nothing. */
export function collapseFromDepth(
  state: TocExpansion,
  depthOf: DepthLookup,
  level: number,
): TocExpansion {
  const target = requestedLevel(level);
  if (target === null) return state;
  return {
    depth: Math.min(state.depth, target),
    // Everything at target and below is shut now and the threshold says so by itself.
    overrides: pruneOverrides(state.overrides, depthOf, depth => depth >= target),
  };
}

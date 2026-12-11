import { describe, it, expect } from 'vitest';
import {
  expandThroughDepth,
  collapseFromDepth,
  type TocExpansion,
} from './tocExpansion';

/**
 * The contract these buttons owe the reader is one-directional: expanding may open
 * sections but never shut one, collapsing may shut them but never open one. That is a
 * property of every section in the tree at once, not of the stored threshold, so the
 * tests read the effective state of a whole sample tree before and after.
 */

// A ragged tree: two top-level sections, one of them deep. Depths are 0-based, as
// walkTree() in TableOfContents.vue produces them.
const TREE: Record<string, number> = {
  'bk.1': 0,
  'bk.1.1': 1,
  'bk.1.1.1': 2,
  'bk.1.1.1.1': 3,
  'bk.1.1.1.1.1': 4,
  'bk.1.1.1.1.1.1': 5,
  'bk.2': 0,
  'bk.2.1': 1,
  'bk.2.2': 1,
  'bk.2.2.1': 2,
};

const MAX_DEPTH = Math.max(...Object.values(TREE));

const depthOf = (pathFull: string): number | undefined => TREE[pathFull];

/** Mirrors isCollapsed() in TableOfContents.vue: the override wins, else the threshold. */
function isCollapsed(state: TocExpansion, pathFull: string): boolean {
  const override = state.overrides[pathFull];
  if (override !== undefined) return override;
  return (depthOf(pathFull) ?? 0) >= state.depth;
}

function collapsedSet(state: TocExpansion): Record<string, boolean> {
  return Object.fromEntries(Object.keys(TREE).map(p => [p, isCollapsed(state, p)]));
}

function state(depth: number, overrides: Record<string, boolean> = {}): TocExpansion {
  return { depth, overrides };
}

/** No section that was open may end up shut. */
function expectNothingClosed(before: TocExpansion, after: TocExpansion) {
  const b = collapsedSet(before);
  const a = collapsedSet(after);
  const closed = Object.keys(TREE).filter(p => !b[p] && a[p]);
  expect(closed, 'expanding closed these sections').toEqual([]);
}

/** No section that was shut may end up open. */
function expectNothingOpened(before: TocExpansion, after: TocExpansion) {
  const b = collapsedSet(before);
  const a = collapsedSet(after);
  const opened = Object.keys(TREE).filter(p => b[p] && !a[p]);
  expect(opened, 'collapsing opened these sections').toEqual([]);
}

describe('expandThroughDepth', () => {
  it('opens every section at or above the requested level', () => {
    const after = expandThroughDepth(state(1), depthOf, 2);
    expect(isCollapsed(after, 'bk.1')).toBe(false);
    expect(isCollapsed(after, 'bk.1.1')).toBe(false);
    expect(isCollapsed(after, 'bk.1.1.1')).toBe(false);
    // Level 3 is below the request and was shut, so it stays shut.
    expect(isCollapsed(after, 'bk.1.1.1.1')).toBe(true);
  });

  it('opens a section the reader had collapsed by hand', () => {
    const before = state(2, { 'bk.1': true });
    const after = expandThroughDepth(before, depthOf, 2);
    expect(isCollapsed(before, 'bk.1')).toBe(true);
    expect(isCollapsed(after, 'bk.1')).toBe(false);
  });

  it('leaves a deeper hand-opened section open, and closes nothing', () => {
    // Threshold 1, but the reader has drilled down and opened one deep section.
    const before = state(1, { 'bk.1.1': false, 'bk.1.1.1': false, 'bk.1.1.1.1': false });
    const after = expandThroughDepth(before, depthOf, 2);
    expect(isCollapsed(after, 'bk.1.1.1.1')).toBe(false);
    expectNothingClosed(before, after);
  });

  it('does not lower the threshold when asked for a shallower level', () => {
    const before = state(4);
    const after = expandThroughDepth(before, depthOf, 1);
    expect(after.depth).toBe(4);
    expectNothingClosed(before, after);
  });

  it('closes nothing from any starting state, at any level', () => {
    const starts = [
      state(0),
      state(1),
      state(2, { 'bk.2': true, 'bk.1.1.1.1.1': false }),
      state(5, { 'bk.1.1': true }),
    ];
    for (const before of starts) {
      for (let level = 0; level <= MAX_DEPTH; level++) {
        expectNothingClosed(before, expandThroughDepth(before, depthOf, level));
      }
    }
  });

  it('opens the whole tree at the deepest level, as Expand All does', () => {
    const after = expandThroughDepth(state(1, { 'bk.2.2': true }), depthOf, MAX_DEPTH);
    expect(Object.values(collapsedSet(after)).every(c => !c)).toBe(true);
  });
});

describe('collapseFromDepth', () => {
  it('shuts every section at or below the requested level', () => {
    const after = collapseFromDepth(state(5), depthOf, 2);
    expect(isCollapsed(after, 'bk.1.1.1')).toBe(true);
    expect(isCollapsed(after, 'bk.1.1.1.1')).toBe(true);
    expect(isCollapsed(after, 'bk.2.2.1')).toBe(true);
    // Levels 0 and 1 are above the request and were open, so they stay open.
    expect(isCollapsed(after, 'bk.1')).toBe(false);
    expect(isCollapsed(after, 'bk.1.1')).toBe(false);
  });

  it('shuts a section the reader had expanded by hand', () => {
    const before = state(1, { 'bk.1.1.1.1.1.1': false });
    const after = collapseFromDepth(before, depthOf, 2);
    expect(isCollapsed(before, 'bk.1.1.1.1.1.1')).toBe(false);
    expect(isCollapsed(after, 'bk.1.1.1.1.1.1')).toBe(true);
  });

  it('leaves a shallower hand-collapsed section shut, and opens nothing', () => {
    const before = state(3, { 'bk.2': true });
    const after = collapseFromDepth(before, depthOf, 2);
    expect(isCollapsed(after, 'bk.2')).toBe(true);
    expectNothingOpened(before, after);
  });

  it('does not raise the threshold when asked for a deeper level', () => {
    const before = state(1);
    const after = collapseFromDepth(before, depthOf, 4);
    expect(after.depth).toBe(1);
    expectNothingOpened(before, after);
  });

  it('opens nothing from any starting state, at any level', () => {
    const starts = [
      state(0),
      state(1),
      state(2, { 'bk.2': true, 'bk.1.1.1.1.1': false }),
      state(5, { 'bk.1.1': true }),
    ];
    for (const before of starts) {
      for (let level = 0; level <= MAX_DEPTH; level++) {
        expectNothingOpened(before, collapseFromDepth(before, depthOf, level));
      }
    }
  });

  it('shuts the whole tree at level 0, as Collapse All does', () => {
    const after = collapseFromDepth(state(3, { 'bk.1.1.1.1': false }), depthOf, 0);
    expect(Object.values(collapsedSet(after)).every(c => c)).toBe(true);
  });
});

describe('the two buttons together', () => {
  /**
   * The toolbar pairs "Expand 0..N" with "Collapse N+1..max", so the pair covers every
   * level exactly once. Pressing both, in either order, has to leave the plain
   * "expanded to N, nothing else" view - no leftover exceptions - which is what makes
   * the pair a tidy-up and each button on its own a one-way nudge.
   */
  it('leaves a clean threshold state, whichever order they are pressed in', () => {
    const starts = [
      state(0),
      state(1),
      state(3, { 'bk.2': true, 'bk.1.1.1.1.1': false }),
      state(6, { 'bk.1.1': true, 'bk.2.2.1': false }),
    ];
    for (const before of starts) {
      for (let level = 0; level <= MAX_DEPTH; level++) {
        const expandFirst = collapseFromDepth(
          expandThroughDepth(before, depthOf, level), depthOf, level + 1,
        );
        const collapseFirst = expandThroughDepth(
          collapseFromDepth(before, depthOf, level + 1), depthOf, level,
        );
        expect(expandFirst).toEqual({ depth: level + 1, overrides: {} });
        expect(collapseFirst).toEqual({ depth: level + 1, overrides: {} });
      }
    }
  });

  it('covers each level once: expanded through N, collapsed from N+1', () => {
    const after = collapseFromDepth(expandThroughDepth(state(1), depthOf, 1), depthOf, 2);
    expect(isCollapsed(after, 'bk.1')).toBe(false);
    expect(isCollapsed(after, 'bk.1.1')).toBe(false);
    expect(isCollapsed(after, 'bk.1.1.1')).toBe(true);
  });
});

describe('odd input', () => {
  it('ignores an empty depth field, which v-model.number reports as NaN', () => {
    const before = state(2, { 'bk.2': true });
    expect(expandThroughDepth(before, depthOf, NaN)).toBe(before);
    expect(collapseFromDepth(before, depthOf, NaN)).toBe(before);
  });

  it('treats a negative level as level 0', () => {
    expect(collapseFromDepth(state(3), depthOf, -2).depth).toBe(0);
    expect(expandThroughDepth(state(0), depthOf, -2).depth).toBe(1);
  });

  it('keeps overrides for paths outside the current tree', () => {
    const stale = { 'other.9.9': true };
    expect(expandThroughDepth(state(1, { ...stale }), depthOf, MAX_DEPTH).overrides).toEqual(stale);
    expect(collapseFromDepth(state(1, { ...stale }), depthOf, 0).overrides).toEqual(stale);
  });

  it('drops the overrides the new threshold already states', () => {
    const after = expandThroughDepth(state(1, { 'bk.1': true, 'bk.2.2.1': false }), depthOf, 1);
    // bk.1 is level 0, now covered by the threshold; bk.2.2.1 is level 2, still an exception.
    expect(after.overrides).toEqual({ 'bk.2.2.1': false });
  });
});

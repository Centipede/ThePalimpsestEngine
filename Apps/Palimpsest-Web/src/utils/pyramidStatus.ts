import type { PyramidSectionRow, PyramidStatusReport } from '../types/library';

/**
 * Reading the essentials pyramid status report.
 *
 * The report is the only honest preview of what a run costs: every step it leaves
 * remaining is one LLM call, and the two kinds of step mean very different things to a
 * maintainer, so nothing here collapses them into a single number.
 */

/**
 * The section-level essentials vocabulary both maintenance endpoints share.
 *
 * 'absorbed' is the switch: present in a start_gather_info body's section.essentials, it
 * selects the pyramid phase over the plain per-section digest phase; present in a
 * remove_records body, it restores the own-text values and clears absorbed_at rather than
 * deleting anything.
 */
export const SECTION_ESSENTIALS = ['digest', 'outline', 'absorbed'] as const;

export const ABSORBED = 'absorbed';

export interface PyramidStepSplit {
    /** Sections whose own-text layer the run would write or REWRITE. */
    downs: PyramidSectionRow[];
    /** Sections that would gain the subtree-level summary. Nothing existing is lost. */
    ups: PyramidSectionRow[];
}

/**
 * The remaining steps, split by direction.
 *
 * `needs` is passed in rather than read off report.needs, which is always
 * ['digest', 'outline'] because the status endpoint is asked for nothing in particular. The
 * panel's own ticks decide what a run would actually ask for - dropping 'outline' drops
 * every down step that was owed for an outline alone - so the preview has to be computed
 * against those, or it overstates the cost of an absorb-only run.
 *
 * With needs equal to the report's own, downs.length + ups.length === steps_remaining.
 */
export function splitPyramidSteps(report: PyramidStatusReport, needs: string[]): PyramidStepSplit {
    const downNeeds = needs.filter(n => n !== ABSORBED);

    const downs = report.sections.filter(row =>
        row.has_text && (!row.digest || !row.own_done || downNeeds.some(n => !row.flags.includes(n))));

    // A leaf is its own subtree: the down step stamps it, and no upward step is owed.
    const ups = report.sections.filter(row => row.children > 0 && !row.absorbed_done);

    return { downs, ups };
}

export interface PyramidProgress {
    done: number;
    total: number;
    /** 0-100, and 100 for an empty subtree rather than NaN. */
    percent: number;
}

/**
 * How far the subtree is absorbed. Vacuous sections - a heading stub with no text and no
 * subsections - can never be done, so leaving them in the denominator would peg a finished
 * run at 99%.
 */
export function pyramidProgress(report: PyramidStatusReport): PyramidProgress {
    const total = report.totals.sections - report.totals.vacuous;
    if (total <= 0) return { done: 0, total: 0, percent: 100 };
    const done = Math.min(report.totals.absorbed_done, total);
    return { done, total, percent: Math.round((done / total) * 100) };
}

export type PyramidRowState = 'stub' | 'legacy' | 'own' | 'absorbed';

/**
 * The one chip that says where a section stands, in precedence order: a stub can hold
 * nothing, a legacy row is a pre-pyramid summary a run would rewrite, and the rest is
 * simply whether the final fields stand for the subtree yet.
 */
export function pyramidRowState(row: PyramidSectionRow): PyramidRowState {
    if (row.vacuous) return 'stub';
    if (row.legacy) return 'legacy';
    if (!row.absorbed_done) return 'own';
    return 'absorbed';
}

const ROW_STATE_LABELS: Record<PyramidRowState, string> = {
    stub: 'stub',
    legacy: 'pre-pyramid',
    own: 'own text only',
    absorbed: 'absorbed',
};

export function pyramidRowStateLabel(row: PyramidSectionRow): string {
    return ROW_STATE_LABELS[pyramidRowState(row)];
}

/**
 * True when the adopt command has not been run on this book yet, so a run would replace
 * summaries the library already has. Worth a banner: it is the one way the pyramid can
 * lose something.
 */
export function hasLegacy(report: PyramidStatusReport): boolean {
    return report.sections.some(row => row.legacy);
}

/** 'up:main.p2' -> { direction: 'up', path: 'main.p2' }; null passes through. */
export function parseStepKey(step: string | null): { direction: string; path: string } | null {
    if (!step) return null;
    const colon = step.indexOf(':');
    if (colon < 0) return { direction: step, path: '' };
    return { direction: step.slice(0, colon), path: step.slice(colon + 1) };
}

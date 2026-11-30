import { describe, it, expect } from 'vitest';
import {
    hasLegacy,
    parseStepKey,
    pyramidProgress,
    pyramidRowState,
    pyramidRowStateLabel,
    splitPyramidSteps,
} from './pyramidStatus';
import type { PyramidSectionRow, PyramidStatusReport } from '../types/library';

function row(overrides: Partial<PyramidSectionRow> = {}): PyramidSectionRow {
    return {
        path_full: 'main.p1',
        label: '1 A part',
        depth: 1,
        has_text: false,
        children: 0,
        vacuous: false,
        digest: true,
        own_done: true,
        legacy: false,
        absorbed_done: true,
        absorbed_at: '2026-11-29T10:12:04Z',
        flags: ['digest', 'outline', 'absorbed'],
        attempts: 0,
        ...overrides,
    };
}

function report(sections: PyramidSectionRow[], totals: Partial<PyramidStatusReport['totals']> = {}): PyramidStatusReport {
    const vacuous = sections.filter(s => s.vacuous).length;
    return {
        root: 'main.p1',
        book: 'rs-det',
        force: false,
        needs: ['digest', 'outline'],
        next_step: null,
        sections,
        totals: {
            sections: sections.length,
            with_text: sections.filter(s => s.has_text).length,
            vacuous,
            own_done: sections.filter(s => s.own_done).length,
            absorbed_done: sections.filter(s => s.absorbed_done).length,
            steps_total: 0,
            steps_remaining: 0,
            steps_abandoned: 0,
            ...totals,
        },
    };
}

describe('splitPyramidSteps', () => {
    it('finds nothing owed in a finished subtree', () => {
        const split = splitPyramidSteps(report([
            row({ path_full: 'main.p1', children: 2 }),
            row({ path_full: 'main.p1.c1', has_text: true, depth: 2 }),
            row({ path_full: 'main.p1.c2', has_text: true, depth: 2 }),
        ]), ['digest', 'outline']);

        expect(split.downs).toEqual([]);
        expect(split.ups).toEqual([]);
    });

    it('owes an up step for a non-leaf that is not absorbed', () => {
        const split = splitPyramidSteps(report([
            row({ path_full: 'main.p1', children: 1, absorbed_done: false, absorbed_at: null, flags: ['digest', 'outline'] }),
            row({ path_full: 'main.p1.c1', has_text: true, depth: 2 }),
        ]), ['digest', 'outline']);

        expect(split.ups.map(r => r.path_full)).toEqual(['main.p1']);
        expect(split.downs).toEqual([]);
    });

    it('owes no up step for a leaf, which is its own subtree', () => {
        const split = splitPyramidSteps(report([
            row({ path_full: 'main.p1.c1', has_text: true, children: 0, absorbed_done: false, absorbed_at: null }),
        ]), ['digest', 'outline']);

        expect(split.ups).toEqual([]);
    });

    it('owes a down step for a section with text and no digest', () => {
        const split = splitPyramidSteps(report([
            row({ path_full: 'main.p1.c1', has_text: true, digest: false, own_done: false, flags: [] }),
        ]), ['digest', 'outline']);

        expect(split.downs.map(r => r.path_full)).toEqual(['main.p1.c1']);
    });

    it('owes a down step for a legacy section, whose own-text layer is missing', () => {
        const split = splitPyramidSteps(report([
            row({ path_full: 'main.p1.c1', has_text: true, own_done: false, legacy: true, flags: ['digest'] }),
        ]), ['digest']);

        expect(split.downs.map(r => r.path_full)).toEqual(['main.p1.c1']);
    });

    it('drops the outline-only down steps when outline is not asked for', () => {
        const sections = [
            // Digest and own layer in place; only the outline flag is missing.
            row({ path_full: 'main.p1.c1', has_text: true, flags: ['digest', 'absorbed'] }),
        ];

        expect(splitPyramidSteps(report(sections), ['digest', 'outline']).downs).toHaveLength(1);
        expect(splitPyramidSteps(report(sections), ['digest']).downs).toHaveLength(0);
    });

    it('ignores absorbed in the down-step needs, since no down step records it', () => {
        const sections = [row({ path_full: 'main.p1.c1', has_text: true, flags: ['digest', 'outline'] })];

        expect(splitPyramidSteps(report(sections), ['digest', 'outline', 'absorbed']).downs).toHaveLength(0);
    });

    it('owes nothing for a textless section, which has no own text to read', () => {
        const split = splitPyramidSteps(report([
            row({ path_full: 'main.p1', has_text: false, digest: false, own_done: false, flags: [] }),
        ]), ['digest', 'outline']);

        expect(split.downs).toEqual([]);
    });

    it('splits steps_remaining exactly, for the needs the report was computed for', () => {
        const rep = report([
            row({ path_full: 'main.p1', children: 2, absorbed_done: false, absorbed_at: null, flags: ['digest', 'outline'] }),
            row({ path_full: 'main.p1.c1', has_text: true, depth: 2, digest: false, own_done: false, flags: [] }),
            row({ path_full: 'main.p1.c2', has_text: true, depth: 2 }),
        ], { steps_remaining: 2 });

        const split = splitPyramidSteps(rep, rep.needs);
        expect(split.downs.length + split.ups.length).toBe(rep.totals.steps_remaining);
    });
});

describe('pyramidProgress', () => {
    it('counts absorbed sections against the sections that can be absorbed', () => {
        const rep = report([
            row({ path_full: 'main.p1', children: 2 }),
            row({ path_full: 'main.p1.c1', has_text: true, absorbed_done: false, absorbed_at: null }),
            row({ path_full: 'main.p1.c2', vacuous: true, digest: false, own_done: false, absorbed_done: false, absorbed_at: null, flags: [] }),
        ]);

        // 3 sections, one of them a stub: 1 of 2 done, not 1 of 3.
        expect(pyramidProgress(rep)).toEqual({ done: 1, total: 2, percent: 50 });
    });

    it('reads a subtree of nothing but stubs as finished, not as NaN', () => {
        const rep = report([
            row({ vacuous: true, digest: false, own_done: false, absorbed_done: false, absorbed_at: null, flags: [] }),
        ]);

        expect(pyramidProgress(rep)).toEqual({ done: 0, total: 0, percent: 100 });
    });
});

describe('pyramidRowState', () => {
    it('calls a textless, childless section a stub', () => {
        expect(pyramidRowState(row({ vacuous: true, legacy: true }))).toBe('stub');
    });

    it('calls a pre-pyramid summary legacy', () => {
        expect(pyramidRowState(row({ legacy: true, own_done: false, absorbed_done: false }))).toBe('legacy');
        expect(pyramidRowStateLabel(row({ legacy: true }))).toBe('pre-pyramid');
    });

    it('calls a section whose final fields cover only itself own text only', () => {
        expect(pyramidRowState(row({ absorbed_done: false, absorbed_at: null }))).toBe('own');
    });

    it('trusts absorbed_done, not absorbed_at: a stamp without the flag is not done', () => {
        // The backend sets absorbed_at but withholds the flag when a child's summary was
        // missing, and reports absorbed_done false for exactly that case.
        expect(pyramidRowState(row({ absorbed_done: false, flags: ['digest', 'outline'] }))).toBe('own');
    });

    it('calls a finished section absorbed', () => {
        expect(pyramidRowState(row())).toBe('absorbed');
    });
});

describe('hasLegacy', () => {
    it('is true as soon as one row is a pre-pyramid summary', () => {
        expect(hasLegacy(report([row(), row({ legacy: true })]))).toBe(true);
    });

    it('is false for an adopted book', () => {
        expect(hasLegacy(report([row(), row()]))).toBe(false);
    });
});

describe('parseStepKey', () => {
    it('splits a step key into direction and path', () => {
        expect(parseStepKey('up:main.p2')).toEqual({ direction: 'up', path: 'main.p2' });
        expect(parseStepKey('down:main.p2.c1')).toEqual({ direction: 'down', path: 'main.p2.c1' });
    });

    it('passes a finished run through as null', () => {
        expect(parseStepKey(null)).toBeNull();
    });
});

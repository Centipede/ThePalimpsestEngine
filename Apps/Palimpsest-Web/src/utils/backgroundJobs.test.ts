import { describe, it, expect } from 'vitest';
import {
    ROOT_LABEL,
    buildJobRows,
    describeGoal,
    describeScan,
    describeStalledPhases,
    describeStopReason,
    jobGlyph,
    jobState,
    remainingContexts,
    taskRootPath,
} from './backgroundJobs';
import type { BackgroundJob, BackgroundTask } from '../types/library';

interface JobStamps {
    started?: string | null;
    stopped?: string | null;
    finished?: string | null;
    reason?: string | null;
    /** An identity scan's cursor: undefined leaves it null, as a gather-info job has it. */
    remaining?: number[] | null;
}

function job(id: number, inSection: string, stamps: JobStamps = {}): BackgroundJob {
    return {
        id,
        in_section: inSection,
        started_at: stamps.started ?? null,
        stopped_at: stamps.stopped ?? null,
        finished_at: stamps.finished ?? null,
        stopped_reason: stamps.reason ?? null,
        gather_info_status: {
            phase: 'blocks_summarize',
            remaining_blocks: null,
            remaining_facets: null,
        },
        match_identity_status: stamps.remaining === undefined
            ? null
            : { remaining_context_ids: stamps.remaining },
    };
}

function scanTask(state: BackgroundTask['match_identity']): BackgroundTask {
    return {
        id: 1,
        goal: 'match-identity',
        title: null,
        language_target: '',
        identity_name: 'Edward Hyde',
        match_identity: state,
        last_sliced_at: null,
        implemented_phases: [],
        jobs: [],
    };
}

// The shape the endpoint returns: children first, the parent section's job last.
const taskJobs: BackgroundJob[] = [
    job(1770, 'main.bog5.kap20.afsnit1', { started: '2026-11-12T08:01:41Z' }),
    job(1771, 'main.bog5.kap20.afsnit2'),
    job(1772, 'main.bog5.kap20.afsnit3'),
    job(1778, 'main.bog5.kap20.afsnit9'),
    job(1779, 'main.bog5.kap20.afsnit10'),
    job(1769, 'main.bog5.kap20'),
];

describe('taskRootPath', () => {
    it('picks the shallowest path', () => {
        expect(taskRootPath(taskJobs)).toBe('main.bog5.kap20');
    });

    it('handles a task with a single job', () => {
        expect(taskRootPath([job(1, 'main.bog5.kap20')])).toBe('main.bog5.kap20');
    });

    it('returns an empty path for no jobs', () => {
        expect(taskRootPath([])).toBe('');
    });
});

describe('jobState', () => {
    it('is queued with no timestamps', () => {
        expect(jobState(job(1, 'a'))).toBe('queued');
    });

    it('is running once started but not stopped', () => {
        expect(jobState(job(1, 'a', { started: 'T1' }))).toBe('running');
    });

    it('is stopped once started and stopped', () => {
        expect(jobState(job(1, 'a', { started: 'T1', stopped: 'T2' }))).toBe('stopped');
    });

    // The whole reason the column exists: these two differ in nothing a timestamp records.
    it('separates a job between slices from one the runner gave up on', () => {
        const between = job(1, 'a', { started: 'T1', stopped: 'T2' });
        const given_up = job(2, 'a', { started: 'T1', stopped: 'T2', reason: 'no_progress' });
        expect(jobState(between)).toBe('stopped');
        expect(jobState(given_up)).toBe('abandoned');
    });

    it('reads a reason with a live grip as abandoned, so the runner bug is visible', () => {
        expect(jobState(job(1, 'a', { started: 'T1', reason: 'resume_limit' }))).toBe('abandoned');
    });

    it('is finished when finished_at is set, whatever the start/stop pair says', () => {
        expect(jobState(job(1, 'a', { started: 'T1', finished: 'T3' }))).toBe('finished');
        expect(jobState(job(1, 'a', { started: 'T1', stopped: 'T2', finished: 'T3' }))).toBe('finished');
        expect(jobState(job(1, 'a', { finished: 'T3' }))).toBe('finished');
        expect(jobState(job(1, 'a', { finished: 'T3', reason: 'no_progress' }))).toBe('finished');
    });
});

describe('jobGlyph', () => {
    it('gives one distinct character per state', () => {
        const glyphs = (['queued', 'running', 'stopped', 'abandoned', 'finished'] as const).map(jobGlyph);
        expect(glyphs).toEqual(['◌', '◐', '●', '⊘', '✔']);
        expect(new Set(glyphs).size).toBe(5);
        expect(glyphs.every((g) => [...g].length === 1)).toBe(true);
    });
});

describe('describeStopReason', () => {
    it('says the known reasons in words', () => {
        expect(describeStopReason('no_progress')).toContain('no progress');
        expect(describeStopReason('resume_limit')).toContain('resumed too many times');
    });

    // The column has no database constraint, so the server's vocabulary can grow without
    // this file hearing about it. An unknown slug must still reach the screen.
    it('shows an unknown slug as itself', () => {
        expect(describeStopReason('something_new')).toBe('something_new');
    });

    it('is empty for no reason at all', () => {
        expect(describeStopReason(null)).toBe('');
    });
});

describe('buildJobRows', () => {
    it('puts the parent job first and sorts children numerically', () => {
        expect(buildJobRows(taskJobs).map((row) => row.label)).toEqual([
            ROOT_LABEL, 'afsnit1', 'afsnit2', 'afsnit3', 'afsnit9', 'afsnit10',
        ]);
    });

    it('indents children one level below the root', () => {
        const rows = buildJobRows(taskJobs);
        expect(rows[0].depth).toBe(0);
        expect(rows.slice(1).every((row) => row.depth === 1)).toBe(true);
    });

    it('nests grandchildren under their own parent', () => {
        const rows = buildJobRows([
            job(3, 'main.kap1.afsnit2'),
            job(2, 'main.kap1.afsnit1.under1'),
            job(4, 'main.kap1.afsnit1'),
            job(1, 'main.kap1'),
        ]);
        expect(rows.map((row) => [row.label, row.depth])).toEqual([
            [ROOT_LABEL, 0],
            ['afsnit1', 1],
            ['afsnit1.under1', 2],
            ['afsnit2', 1],
        ]);
    });

    it('carries the state of each job through', () => {
        const rows = buildJobRows(taskJobs);
        expect(rows.find((row) => row.label === 'afsnit1')?.state).toBe('running');
        expect(rows.find((row) => row.label === 'afsnit2')?.state).toBe('queued');
    });

    it('labels a single-job task as the root', () => {
        const rows = buildJobRows([job(1, 'main.bog5.kap20')]);
        expect(rows).toHaveLength(1);
        expect(rows[0]).toMatchObject({ label: ROOT_LABEL, depth: 0 });
    });

    it('keeps the full path for a job that is not under the root', () => {
        const rows = buildJobRows([job(1, 'main.kap1'), job(2, 'other.kap9')]);
        const stray = rows.find((row) => row.job.id === 2);
        expect(stray).toMatchObject({ label: 'other.kap9', depth: 0 });
    });
});

describe('describeGoal', () => {
    it('spells out the goals the server sends as slugs', () => {
        expect(describeGoal('gather-info')).toBe('Gathering information');
        expect(describeGoal('match-identity')).toBe('Looking for one identity');
    });

    it('shows an unknown goal as itself rather than hiding it', () => {
        expect(describeGoal('something-new')).toBe('something-new');
    });
});

describe('describeScan', () => {
    it('says nothing about a task that is not a scan', () => {
        expect(describeScan({ ...scanTask(null), goal: 'gather-info' })).toBe('');
    });

    it('prefers the runner\'s own note to anything it would say itself', () => {
        // The note is why a scan parked, and it is written for a person to read.
        const note = 'Every chapter within reach has been looked at.';
        expect(describeScan(scanTask({ phase: 'dormant', note }))).toBe(note);
    });

    it('describes the dossier phase as reading up, not as scanning', () => {
        expect(describeScan(scanTask({ phase: 'build_dossier' }))).toContain('Reading up');
    });

    it('counts how far out the frontier has reached', () => {
        expect(describeScan(scanTask({ phase: 'scanning', frontier: { radius: 2 } })))
            .toContain('2 step(s) out');
        expect(describeScan(scanTask({ phase: 'scanning', frontier: { radius: 0 } })))
            .toContain('the chapter it started in');
    });
});

describe('remainingContexts', () => {
    it('tells "not counted yet" apart from "none left"', () => {
        // The seeding is lazy: a chapter the runner has not opened reports neither.
        expect(remainingContexts(job(1, 'main.ch1'))).toBeNull();
        expect(remainingContexts(job(2, 'main.ch1', { remaining: null }))).toBeNull();
        expect(remainingContexts(job(3, 'main.ch1', { remaining: [] }))).toBe(0);
        expect(remainingContexts(job(4, 'main.ch1', { remaining: [7, 8] }))).toBe(2);
    });
});

describe('describeStalledPhases', () => {
    function gatherTask(phases: string[], jobs: BackgroundJob[]): BackgroundTask {
        return { ...scanTask(null), goal: 'gather-info', implemented_phases: phases, jobs };
    }

    it('says nothing when every queued job is at a phase the server can run', () => {
        const task = gatherTask(['blocks_summarize'], [job(1, 'main.ch1')]);
        expect(describeStalledPhases(task)).toBe('');
    });

    it('names the phases the server cannot run yet, and says nothing is lost', () => {
        const task = gatherTask([], [job(1, 'main.ch1')]);
        expect(describeStalledPhases(task)).toContain('cannot run blocks_summarize yet');
        expect(describeStalledPhases(task)).toContain('Nothing is lost');
    });

    it('ignores jobs that are finished or given up on', () => {
        // Neither is waiting on anything, so neither is a reason to explain a stall.
        const task = gatherTask([], [
            job(1, 'main.ch1', { finished: '2026-12-26T08:00:00Z' }),
            job(2, 'main.ch2', { reason: 'no_progress' }),
        ]);
        expect(describeStalledPhases(task)).toBe('');
    });

    it('says nothing about a scan, which has no phases of this kind', () => {
        expect(describeStalledPhases(scanTask({ phase: 'scanning' }))).toBe('');
    });
});

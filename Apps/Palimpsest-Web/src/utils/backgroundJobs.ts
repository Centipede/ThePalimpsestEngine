import type { BackgroundJob, BackgroundTask } from '../types/library';

/**
 * What a job's timestamps say about it. `stopped` means a thread picked the job up and
 * released it again without finishing: more work remains, but nothing is running.
 *
 * `abandoned` is the one state the timestamps cannot express. Releasing a slice is what
 * stopping *is*, so a job waiting for its next slice and a job the runner has given up on
 * carry the same started/stopped pair - only `stopped_reason` tells them apart.
 */
export type JobState = 'queued' | 'running' | 'stopped' | 'abandoned' | 'finished';

/** The label used for the task's own root section, which has no path below the root. */
export const ROOT_LABEL = '(root)';

export interface JobRow {
    job: BackgroundJob;
    /** Dot-segments below the task root; 0 for the root job itself. */
    depth: number;
    /** The path relative to the task root, or ROOT_LABEL. */
    label: string;
    state: JobState;
}

const GLYPHS: Record<JobState, string> = {
    queued: '◌',    // dotted circle: nothing has touched it
    running: '◐',   // half-filled circle: a thread is working on it
    stopped: '●',   // filled circle: started and released again
    abandoned: '⊘', // struck circle: released and not coming back
    finished: '✔',  // check: finished_at is set
};

export function jobGlyph(state: JobState): string {
    return GLYPHS[state];
}

export function jobState(job: BackgroundJob): JobState {
    // finished_at wins: a finished job reads as done whatever its start/stop pair looks like.
    if (job.finished_at) return 'finished';
    // Ahead of the timestamps, which only say what has happened: the reason is the one
    // field that says nothing more will. A job carrying both a reason and a live grip is a
    // bug in the runner, and reading it as abandoned shows that rather than hiding it
    // behind a half-filled circle.
    if (job.stopped_reason) return 'abandoned';
    if (job.started_at && !job.stopped_at) return 'running';
    if (job.started_at) return 'stopped';
    return 'queued';
}

/** The words for a stop reason. An unknown slug is shown as itself rather than hidden. */
const STOP_REASONS: Record<string, string> = {
    no_progress: 'the runner made no progress on it three slices running',
    resume_limit: 'it was resumed too many times after the runner died on it',
};

export function describeStopReason(reason: string | null): string {
    if (!reason) return '';
    return STOP_REASONS[reason] ?? reason;
}

/**
 * The goals in words. The slugs are the server's vocabulary and read like slugs; the panel
 * is the one place a person sees them, so it is the one place that should spell them out.
 */
const GOALS: Record<string, string> = {
    'gather-info': 'Gathering information',
    'match-identity': 'Looking for one identity',
    translate: 'Translating',
};

export function describeGoal(goal: string): string {
    return GOALS[goal] ?? goal;
}

/**
 * What an identity scan is doing, in a sentence, or '' for any other goal.
 *
 * The scan's progress is on the task rather than on its jobs, so this is the only line in
 * the panel that says whether anything is happening: a scan's jobs are not gripped one at a
 * time the way a gather-info job is, and three of them can be drained by one call.
 */
export function describeScan(task: BackgroundTask): string {
    if (task.goal !== 'match-identity') return '';
    const state = task.match_identity;
    if (!state) return 'Queued';
    if (state.note) return state.note;
    switch (state.phase) {
        case 'build_dossier':
            return 'Reading up on this identity before looking for it.';
        case 'dormant':
            return 'Parked. It wakes when another chapter is linked to this identity.';
        case 'scanning': {
            const radius = state.frontier?.radius ?? 0;
            return radius
                ? `Looking outwards from the chapter it started in, ${radius} step(s) out so far.`
                : 'Looking in the chapter it started in.';
        }
        default:
            return 'Queued';
    }
}

/**
 * Why a gather-info task is sitting still, when it is, or '' when it is not.
 *
 * The runner leaves a job at a phase it cannot walk *queued*, which is what it is: failing
 * it would spend three attempts and then advance it past work nobody did. But a task, eight
 * jobs and no explanation reads as a broken server, so the panel says it in words.
 */
export function describeStalledPhases(task: BackgroundTask): string {
    if (task.goal !== 'gather-info') return '';
    const implemented = task.implemented_phases ?? [];
    const stalled = new Set<string>();
    for (const job of task.jobs) {
        if (job.finished_at || job.stopped_reason) continue;
        const phase = job.gather_info_status?.phase;
        if (phase && !implemented.includes(phase)) stalled.add(phase);
    }
    if (stalled.size === 0) return '';
    const phases = [...stalled].sort().join(', ');
    return `Queued, and waiting: this server cannot run ${phases} yet. `
        + 'Nothing is lost and nothing is being retried.';
}

/**
 * How many of a section's contexts the scan still has to ask about, or null when this is
 * not a scan job or nobody has counted yet. Null and 0 are different answers: the counting
 * is lazy, so a section the runner has not opened yet reports null, not "none left".
 */
export function remainingContexts(job: BackgroundJob): number | null {
    const remaining = job.match_identity_status?.remaining_context_ids;
    return remaining == null ? null : remaining.length;
}

function segments(path: string): string[] {
    return path ? path.split('.') : [];
}

/**
 * The shallowest in_section across the jobs: the section the task was started on. The task
 * title is not parsed for it, since that carries a book prefix and free-text suffix.
 */
export function taskRootPath(jobs: BackgroundJob[]): string {
    let root = '';
    let shortest = Infinity;
    for (const job of jobs) {
        const depth = segments(job.in_section).length;
        if (depth < shortest) {
            shortest = depth;
            root = job.in_section;
        }
    }
    return root;
}

/** Depth-first order: a parent before its children, numeric-aware within a level. */
function comparePaths(a: string, b: string): number {
    const left = segments(a);
    const right = segments(b);
    for (let i = 0; i < Math.min(left.length, right.length); i++) {
        if (left[i] === right[i]) continue;
        return left[i].localeCompare(right[i], undefined, { numeric: true });
    }
    // One path is a prefix of the other, so it is the ancestor and comes first.
    return left.length - right.length;
}

/**
 * The task's jobs as a flat list in tree order, each annotated with how deep below the task
 * root it sits, the path fragment to show for it, and what its timestamps say about it.
 */
export function buildJobRows(jobs: BackgroundJob[]): JobRow[] {
    const root = taskRootPath(jobs);
    const rootSegments = segments(root);

    return [...jobs]
        .sort((a, b) => comparePaths(a.in_section, b.in_section))
        .map((job) => {
            const own = segments(job.in_section);
            const under = own.length > rootSegments.length
                && rootSegments.every((segment, i) => own[i] === segment);

            let depth = 0;
            let label = job.in_section;
            if (job.in_section === root) {
                label = ROOT_LABEL;
            } else if (under) {
                depth = own.length - rootSegments.length;
                label = own.slice(rootSegments.length).join('.');
            }
            // Anything else keeps its full path at depth 0: a job outside the root is not
            // expected, but it should still be readable rather than mislabelled.

            return { job, depth, label, state: jobState(job) };
        });
}

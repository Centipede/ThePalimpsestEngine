// @vitest-environment jsdom
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { readonly, ref } from 'vue';
import { createPinia, setActivePinia } from 'pinia';
import { flushPromises, mount } from '@vue/test-utils';
import type { BackgroundTask } from '../../../types/library';
import SectionAdminInfoPanel from './SectionAdminInfoPanel.vue';

/**
 * The panel has one job here: show what the runner is doing in this section, for either
 * goal. The two goals are shaped differently -- a gather-info run's progress is in its
 * jobs, one per section with a phase and a cursor; an identity scan's is on the *task*,
 * because a triage batch spans several of its jobs -- so a panel written for one shows
 * four empty cells per chapter for the other, and says "match-identity" where a person
 * wants a name.
 *
 * Mounted against a stubbed fetch rather than a stubbed api module, so api/http is in the
 * path too: what the panel does with the body on the wire is the thing that has to be
 * right.
 */

vi.mock('../../../composables/useAuth', () => ({
    useAuth: () => ({
        isStaff: readonly(ref(true)),
        token: readonly(ref<string | null>('test-token')),
        isAuthenticated: readonly(ref(true)),
        login: vi.fn(),
        logout: vi.fn(),
    }),
}));

const sectionData = {
    section: { info: null, findings: { contexts: {} }, essentials: {} },
    contents: [],
} as never;

function aScan(state: BackgroundTask['match_identity']): BackgroundTask {
    return {
        id: 7,
        goal: 'match-identity',
        title: null,
        language_target: '',
        identity_name: 'Edward Hyde',
        match_identity: state,
        last_sliced_at: '2026-12-26T09:00:00Z',
        implemented_phases: [],
        jobs: [
            {
                id: 11,
                in_section: 'main.ch1',
                started_at: null,
                stopped_at: null,
                finished_at: null,
                stopped_reason: null,
                gather_info_status: { phase: 'blocks_summarize', remaining_blocks: null, remaining_facets: null },
                match_identity_status: { remaining_context_ids: [4, 5, 6] },
            },
            {
                id: 12,
                in_section: 'main.ch2',
                started_at: null,
                stopped_at: null,
                finished_at: '2026-12-26T08:00:00Z',
                stopped_reason: null,
                gather_info_status: { phase: 'blocks_summarize', remaining_blocks: null, remaining_facets: null },
                match_identity_status: { remaining_context_ids: [] },
            },
            {
                id: 13,
                in_section: 'main.ch3',
                started_at: null,
                stopped_at: null,
                finished_at: null,
                stopped_reason: null,
                // Never opened: the seeding is lazy, and null is not the same as none left.
                match_identity_status: null,
                gather_info_status: { phase: 'blocks_summarize', remaining_blocks: null, remaining_facets: null },
            },
        ],
    };
}

const aGatherRun: BackgroundTask = {
    id: 8,
    goal: 'gather-info',
    title: 'Gathering over main.ch1',
    language_target: '',
    identity_name: null,
    match_identity: null,
    last_sliced_at: null,
    // The phase the one job below sits at, so this task is not reported as stalled: the
    // stalled wording has its own test.
    implemented_phases: ['section_essentials_pyramid'],
    jobs: [
        {
            id: 21,
            in_section: 'main.ch1',
            started_at: '2026-12-26T09:00:00Z',
            stopped_at: null,
            finished_at: null,
            stopped_reason: null,
            gather_info_status: {
                phase: 'section_essentials_pyramid',
                remaining_blocks: null,
                remaining_facets: null,
            },
            match_identity_status: null,
        },
    ],
};

function serve(task: BackgroundTask | null) {
    vi.stubGlobal('fetch', vi.fn(async (url: string) => {
        if (String(url).includes('active_background_task')) {
            return new Response(task ? JSON.stringify(task) : '', { status: 200 });
        }
        return new Response('', { status: 200 });
    }));
}

async function panel(task: BackgroundTask | null) {
    serve(task);
    const wrapper = mount(SectionAdminInfoPanel, {
        props: { machineName: 'jekyll', sectionPath: 'main.ch1', sectionData },
        global: {
            config: { compilerOptions: { isCustomElement: (tag: string) => tag.startsWith('sl-') } },
        },
    });
    await flushPromises();
    return wrapper;
}

describe('SectionAdminInfoPanel, following the runner', () => {
    beforeEach(() => setActivePinia(createPinia()));
    afterEach(() => vi.unstubAllGlobals());

    it('names the identity a scan is looking for, since a scan has no title', async () => {
        const wrapper = await panel(aScan({ phase: 'scanning', frontier: { radius: 1 } }));
        expect(wrapper.find('.active-task__goal').text()).toBe('Looking for one identity');
        expect(wrapper.find('.active-task__title').text()).toBe('Edward Hyde');
    });

    it('shows a parked scan with the runner\'s own words for why', async () => {
        const note = 'The runner gave up on this scan: it made no progress three slices running.';
        const wrapper = await panel(aScan({ phase: 'dormant', note }));
        const line = wrapper.find('.active-task__scan');
        expect(line.text()).toContain(note);
        expect(line.classes()).toContain('active-task__scan--parked');
    });

    it('counts each chapter\'s mentions still to ask about, and marks the one not yet opened', async () => {
        const wrapper = await panel(aScan({ phase: 'scanning', frontier: { radius: 1 } }));
        const cells = wrapper.findAll('.job-row__phase').map((cell) => cell.text());
        // ch1 has three left, ch2 is done, ch3 has never been opened.
        expect(cells).toEqual(['3', '✓', '?']);
    });

    it('does not show a scan the phase, facet and block columns it has no values for', async () => {
        const wrapper = await panel(aScan({ phase: 'scanning' }));
        expect(wrapper.find('.job-row__facets').exists()).toBe(false);
        expect(wrapper.text()).not.toContain('BS');
    });

    it('still shows a gather-info run as it did, with its phase abbreviated', async () => {
        const wrapper = await panel(aGatherRun);
        expect(wrapper.find('.active-task__goal').text()).toBe('Gathering information');
        expect(wrapper.find('.active-task__title').text()).toBe('Gathering over main.ch1');
        expect(wrapper.find('.job-row__phase').text()).toBe('SP');
        expect(wrapper.find('.active-task__scan').exists()).toBe(false);
    });

    it('says why a gather-info task is sitting still, rather than showing rows that never start', async () => {
        // The complaint that produced this: a task, eight jobs, and nothing in the panel or
        // the log to say that the phase they sit at is not built on this server yet.
        const stalled: BackgroundTask = {
            ...aGatherRun,
            implemented_phases: [],
            jobs: [{ ...aGatherRun.jobs[0], started_at: null }],
        };
        const wrapper = await panel(stalled);
        const line = wrapper.find('.active-task__scan');
        expect(line.text()).toContain('cannot run section_essentials_pyramid yet');
        expect(line.text()).toContain('Nothing is lost');
    });

    it('says there is nothing running when the endpoint sends an empty body', async () => {
        const wrapper = await panel(null);
        expect(wrapper.find('.no-active-task').exists()).toBe(true);
    });
});

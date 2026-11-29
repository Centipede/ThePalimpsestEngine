// @vitest-environment jsdom
import { describe, it, expect, beforeAll, beforeEach, afterEach, vi } from 'vitest';
import { readonly, ref } from 'vue';
import { createPinia, setActivePinia } from 'pinia';
import { flushPromises, mount } from '@vue/test-utils';
import { useFacetsStore } from '../../../stores/facets';
import type { PyramidStatusReport, SectionContentResponse } from '../../../types/library';
import ConfirmDialog from '../../worktools/ConfirmDialog.vue';
import SectionAdminToolsPanel from './SectionAdminToolsPanel.vue';

/**
 * What the panel sends and what it says back - the two things the mid-level `contexts`
 * group changed. The request body is asserted through a stubbed fetch rather than a
 * stubbed api module, so api/maintenance and api/http are in the path too: the body on
 * the wire is the thing that has to be right.
 *
 * The same applies, more sharply, to the pyramid controls further down: both maintenance
 * endpoints take an untyped body and validate nothing, so a wrong string in
 * section.essentials makes a real LLM call and persists nothing - and 'absorbed' is the
 * one string that decides between a per-section digest and a pyramid walk over the whole
 * subtree. Neither mistake shows up anywhere but in the request.
 *
 * One fetch stub serves both: useEssentialsPyramidStatus reaches the network through the
 * same apiFetch that api/http sits on, and apiFetch calls global fetch.
 */

// useAuth keeps its state at module scope and reads localStorage as the module is
// evaluated, so mocking is the only way to hold a token.
vi.mock('../../../composables/useAuth', () => ({
    useAuth: () => ({
        isStaff: readonly(ref(true)),
        token: readonly(ref<string | null>('test-token')),
        isAuthenticated: readonly(ref(true)),
        login: vi.fn(),
        logout: vi.fn(),
    }),
}));

/** people runs at both levels, institutions at section level only, works at content level only. */
const bookStructure = {
    book: {
        facet_applications_cascaded: [
            { facet: 1, use_section_one: true, use_content_all: true },
            { facet: 2, use_section_one: true, use_content_all: false },
            { facet: 3, use_section_one: false, use_content_all: true },
        ],
    },
} as never;

function sectionData(contexts: Record<string, unknown[]> = {}) {
    return {
        section: { info: null, findings: { contexts } },
        contents: [],
    } as never;
}

/**
 * A section whose manifest records everything done, so nothing is suggested by default.
 * Kept apart from sectionData() above, whose `info: null` leaves the whole scheme owed:
 * the pyramid tests assert request bodies verbatim and need a panel that opens empty.
 */
const finishedSectionData = {
    section: {
        path_full: 'main.p1',
        info: { processing_manifest: { completed: { facets: [], facet_contexts: [], essentials: ['digest', 'outline'] }, log: [] } },
        findings: { contexts: {} },
    },
    contents: [],
    segments: [],
} as unknown as SectionContentResponse;

const report: PyramidStatusReport = {
    root: 'main.p1',
    book: 'a-book',
    force: false,
    needs: ['digest', 'outline'],
    next_step: 'up:main.p1',
    totals: {
        sections: 3, with_text: 2, vacuous: 0, own_done: 3, absorbed_done: 2,
        steps_total: 3, steps_remaining: 1, steps_abandoned: 0,
    },
    sections: [
        {
            path_full: 'main.p1', label: '1 A part', depth: 1, has_text: false, children: 2,
            vacuous: false, digest: true, own_done: true, legacy: false, absorbed_done: false,
            absorbed_at: null, flags: ['digest', 'outline'], attempts: 0,
        },
        {
            path_full: 'main.p1.c1', label: '1.1 A chapter', depth: 2, has_text: true, children: 0,
            vacuous: false, digest: true, own_done: true, legacy: false, absorbed_done: true,
            absorbed_at: '2026-11-29T10:12:04Z', flags: ['digest', 'outline', 'absorbed'], attempts: 0,
        },
        {
            path_full: 'main.p1.c2', label: '1.2 Another chapter', depth: 2, has_text: true, children: 0,
            vacuous: false, digest: true, own_done: true, legacy: false, absorbed_done: true,
            absorbed_at: '2026-11-29T10:14:00Z', flags: ['digest', 'outline', 'absorbed'], attempts: 0,
        },
    ],
};

let fetchMock: ReturnType<typeof vi.fn>;
let maintenanceAnswer: { body: unknown; ok: boolean } = { body: null, ok: true };
let statusAnswer: unknown = null;

function response(body: unknown, ok: boolean) {
    return {
        ok,
        status: ok ? 200 : 400,
        json: async () => body,
        text: async () => JSON.stringify(body),
    };
}

/**
 * What the two maintenance endpoints answer. Routed by URL rather than set outright,
 * because a panel showing the pyramid reads its status over the same fetch and one test
 * needs both bodies in one run.
 */
function answerWith(body: unknown, ok = true) {
    maintenanceAnswer = { body, ok };
}

/** What the read-only pyramid status endpoint answers. */
function answerStatusWith(body: unknown) {
    statusAnswer = body;
}

beforeAll(() => {
    // Shoelace components observe their own size on connect; jsdom has no ResizeObserver.
    globalThis.ResizeObserver = class {
        observe() {}
        unobserve() {}
        disconnect() {}
    } as unknown as typeof ResizeObserver;
});

beforeEach(() => {
    setActivePinia(createPinia());
    useFacetsStore().facetQueries = [
        { id: 1, name: 'People', machine_name_singular: 'person', machine_name_plural: 'people', symbol: 'P' },
        { id: 2, name: 'Institutions', machine_name_singular: 'institution', machine_name_plural: 'institutions', symbol: 'I' },
        { id: 3, name: 'Works', machine_name_singular: 'work', machine_name_plural: 'works', symbol: 'W' },
    ] as never;

    fetchMock = vi.fn((url: string) => Promise.resolve(
        String(url).includes('essentials_pyramid_status')
            ? response(statusAnswer, true)
            : response(maintenanceAnswer.body, maintenanceAnswer.ok),
    ));
    vi.stubGlobal('fetch', fetchMock);
    answerWith({ status: 'success', deleted_counts: { finding_contexts: 2 } });
    answerStatusWith(report);
});

afterEach(() => {
    vi.unstubAllGlobals();
});

type PanelOverrides = Partial<{ machineName: string; sectionPath: string; bookStructure: unknown }>;

function mountPanel(data: unknown = sectionData(), overrides: PanelOverrides = {}) {
    return mount(SectionAdminToolsPanel, {
        props: {
            machineName: 'a-book',
            sectionPath: 'main.ch1',
            bookStructure,
            sectionData: data as never,
            ...overrides,
        } as never,
        global: {
            config: { compilerOptions: { isCustomElement: (tag: string) => tag.startsWith('sl-') } },
            stubs: { ConfirmDialog: true },
        },
    });
}

/**
 * The pyramid tests mount at the report fixture's own path and without a facet scheme:
 * the fixture's manifest records no facets as done, so the scheme would seed
 * section.facets and the bodies asserted below would be reading it rather than the tick.
 * SectionPyramidPanel is deliberately left unstubbed - its rows are what two of them read.
 */
function mountPyramid() {
    return mountPanel(finishedSectionData, { bookStructure: undefined, sectionPath: 'main.p1' });
}

type Panel = ReturnType<typeof mountPanel>;

/** One checkbox, addressed the way the panel groups them. */
function box(wrapper: Panel, half: 'gather' | 'delete', level: string, value: string) {
    const halves = wrapper.findAll('sl-details');
    const scope = half === 'gather' ? halves[0] : halves[1];
    const found = scope.find(`[data-level="${level}"] [data-value="${value}"]`);
    expect(found.exists()).toBe(true);
    return found;
}

/**
 * Shoelace is not upgraded under jsdom, so the box's own state is set by hand before the
 * event it would have emitted. For the same reason a boolean prop lands as the string
 * "true" or "false" on the element rather than as a property.
 */
async function tick(target: ReturnType<typeof box>, checked = true) {
    (target.element as unknown as { checked: boolean }).checked = checked;
    await target.trigger('sl-change');
}

function isDisabled(target: ReturnType<typeof box>): boolean {
    return target.attributes('disabled') === 'true';
}

async function press(wrapper: Panel, half: 'gather' | 'delete') {
    const halves = wrapper.findAll('sl-details');
    const scope = half === 'gather' ? halves[0] : halves[1];
    await scope.find('sl-button').trigger('click');
    await flushPromises();
}

function lastBody(): Record<string, never> {
    const [, init] = fetchMock.mock.calls[fetchMock.mock.calls.length - 1];
    return JSON.parse(init.body);
}

function lastUrl(): string {
    return fetchMock.mock.calls[fetchMock.mock.calls.length - 1][0];
}

/**
 * Every call to one endpoint. The pyramid status read is a bodyless GET that can land
 * after the call under test, so the pyramid tests count and read calls by URL rather
 * than reaching for the last one.
 */
const callsTo = (fragment: string) =>
    fetchMock.mock.calls.filter(call => String(call[0]).includes(fragment));

function bodyOf(call: unknown[]): Record<string, never> {
    return JSON.parse((call[1] as RequestInit).body as string);
}

describe('SectionAdminToolsPanel', () => {
    it('offers the mid level in both halves', () => {
        const wrapper = mountPanel();
        expect(wrapper.findAll('[data-level="contexts"]')).toHaveLength(2);
        expect(wrapper.findAll('[data-level="section"]')).toHaveLength(2);
        expect(wrapper.findAll('[data-level="content"]')).toHaveLength(2);
    });

    it('lists no essentials at the mid level: there is nothing there of that kind', () => {
        const wrapper = mountPanel();
        const contexts = wrapper.findAll('[data-level="contexts"]')[0];

        expect(contexts.find('[data-value="digest"]').exists()).toBe(false);
        expect(contexts.find('[data-value="people"]').exists()).toBe(true);
    });

    it('removes a grouping without touching the block findings', async () => {
        const wrapper = mountPanel();
        await tick(box(wrapper, 'delete', 'contexts', 'people'));
        await press(wrapper, 'delete');

        expect(lastUrl()).toBe('/testbooks/api/v1/book/a-book/section/main.ch1/maintenance/remove_records');
        expect(lastBody()).toEqual({
            section: { essentials: [], facets: [] },
            contexts: { facets: ['people'], include_identified: false },
            content: { essentials: [], facets: [] },
        });
    });

    it('gathers a grouping without re-running the extraction', async () => {
        const wrapper = mountPanel();
        await tick(box(wrapper, 'gather', 'contexts', 'works'));
        await press(wrapper, 'gather');

        expect(lastUrl()).toBe('/testbooks/api/v1/book/a-book/section/main.ch1/maintenance/job/start_gather_info');
        expect(lastBody().contexts).toEqual({ facets: ['works'] });
        expect(lastBody().content).toEqual({ essentials: [], facets: [] });
        expect(wrapper.emitted('job-started')).toHaveLength(1);
    });

    it('will not fire a removal with nothing ticked', async () => {
        const wrapper = mountPanel();
        const remove = wrapper.findAll('sl-details')[1].find('sl-button');

        expect(isDisabled(remove)).toBe(true);
        await tick(box(wrapper, 'delete', 'contexts', 'people'));
        expect(isDisabled(remove)).toBe(false);
    });

    it('ticks exactly what the book applies at a level when All is pressed', async () => {
        const wrapper = mountPanel();
        const contexts = wrapper.findAll('[data-level="contexts"]')[1];
        await contexts.find('.portal-group-all').trigger('sl-change');
        await press(wrapper, 'delete');

        // people and works are applied at content level; institutions is section-only.
        expect(lastBody().contexts).toEqual({ facets: ['people', 'works'], include_identified: false });
        expect(lastBody().section).toEqual({ essentials: [], facets: [] });
    });

    it('clears the level when All is pressed again', async () => {
        const wrapper = mountPanel();
        const contexts = wrapper.findAll('[data-level="contexts"]')[1];
        await contexts.find('.portal-group-all').trigger('sl-change');
        await contexts.find('.portal-group-all').trigger('sl-change');

        expect(isDisabled(wrapper.findAll('sl-details')[1].find('sl-button'))).toBe(true);
    });

    it('offers no All at a level the book applies nothing to', () => {
        const wrapper = mount(SectionAdminToolsPanel, {
            props: {
                machineName: 'a-book',
                sectionPath: 'main.ch1',
                bookStructure: { book: { facet_applications_cascaded: [] } } as never,
                sectionData: sectionData(),
            },
            global: {
                config: { compilerOptions: { isCustomElement: (tag: string) => tag.startsWith('sl-') } },
                stubs: { ConfirmDialog: true },
            },
        });

        const contexts = wrapper.findAll('[data-level="contexts"]')[1];
        expect(isDisabled(contexts.find('.portal-group-all'))).toBe(true);
    });

    it('asks before taking a human’s own work, and not before anything else', async () => {
        const wrapper = mountPanel();
        const dialog = () => wrapper.findComponent(ConfirmDialog);

        await tick(box(wrapper, 'delete', 'contexts', 'people'));
        await press(wrapper, 'delete');
        expect(dialog().props('open')).toBe(false);
        expect(fetchMock).toHaveBeenCalledTimes(1);

        await tick(box(wrapper, 'delete', 'contexts', 'people'));
        await tick(wrapper.findAll('[data-level="contexts"]')[1].find('.portal-checkbox-grave'));
        await press(wrapper, 'delete');

        expect(dialog().props('open')).toBe(true);
        // Nothing has gone to the server yet; the dialog's own button sends it.
        expect(fetchMock).toHaveBeenCalledTimes(1);
    });

    it('sends include_identified once the dialog is confirmed', async () => {
        const wrapper = mountPanel();
        await tick(box(wrapper, 'delete', 'contexts', 'people'));
        await tick(wrapper.findAll('[data-level="contexts"]')[1].find('.portal-checkbox-grave'));
        await press(wrapper, 'delete');

        wrapper.findComponent(ConfirmDialog).vm.$emit('confirm');
        await flushPromises();

        expect(lastBody().contexts).toEqual({ facets: ['people'], include_identified: true });
        expect(wrapper.emitted('records-removed')).toHaveLength(1);
    });

    it('says what a removal did', async () => {
        const wrapper = mountPanel();
        await tick(box(wrapper, 'delete', 'contexts', 'people'));
        await press(wrapper, 'delete');

        const alerts = wrapper.findAll('sl-alert').map(a => a.text());
        expect(alerts.some(text => text.includes('Removed 2 groupings.'))).toBe(true);
    });

    it('reports what the server spared as a caveat, not a failure', async () => {
        answerWith({
            status: 'success',
            deleted_counts: { finding_contexts: 4 },
            preserved_counts: { identified_contexts: 3 },
        });

        const wrapper = mountPanel();
        await tick(box(wrapper, 'delete', 'contexts', 'people'));
        await press(wrapper, 'delete');

        const alert = wrapper.findAll('sl-alert').find(a => a.text().includes('Kept 3 identified groupings'));
        expect(alert).toBeDefined();
        expect(alert!.attributes('variant')).toBe('warning');
    });

    it('shows a refused gather in its own half of the panel', async () => {
        // The maintenance endpoints answer `{ status, message }` rather than DRF's own
        // `detail`, and a gather with nothing to plan is a 400 the admin should read.
        answerWith({ status: 'error', message: 'No phases planned based on requirements' }, false);

        const wrapper = mountPanel();
        await tick(box(wrapper, 'gather', 'contexts', 'people'));
        await press(wrapper, 'gather');

        const alerts = wrapper.findAll('sl-alert').map(a => a.text());
        expect(alerts.some(text => text.includes('No phases planned based on requirements'))).toBe(true);
        expect(wrapper.emitted('job-started')).toBeUndefined();
    });

    it('shows the server’s own explanation of a refusal', async () => {
        answerWith({ error: 'That section is locked.' }, false);

        const wrapper = mountPanel();
        await tick(box(wrapper, 'delete', 'contexts', 'people'));
        await press(wrapper, 'delete');

        const alerts = wrapper.findAll('sl-alert').map(a => a.text());
        expect(alerts.some(text => text.includes('That section is locked.'))).toBe(true);
        expect(wrapper.emitted('records-removed')).toBeUndefined();
    });

    /* ------------------------------------------------------- the essentials pyramid */

    it('mounts with nothing suggested for a finished section', () => {
        const wrapper = mountPyramid();
        expect(wrapper.find('.section-admin-actions-portal').exists()).toBe(true);
        expect(isDisabled(wrapper.findAll('sl-details')[0].find('sl-button'))).toBe(true);
    });

    it('never suggests absorb: a subtree-wide run stays a deliberate tick', () => {
        const wrapper = mountPyramid();

        // A custom element keeps the bound value as an attribute, so unticked reads 'false'.
        expect(box(wrapper, 'gather', 'section', 'absorbed').attributes('checked')).toBe('false');
        // Digest and Outline would be suggested from a manifest owing them; absorb never is.
        expect(box(wrapper, 'gather', 'section', 'digest').attributes('checked')).toBe('false');
    });

    it('sends absorbed in section.essentials, in one request, when Absorb is ticked', async () => {
        const wrapper = mountPyramid();
        await tick(box(wrapper, 'gather', 'section', 'absorbed'));
        await flushPromises();

        await press(wrapper, 'gather');

        const starts = callsTo('maintenance/job/start_gather_info');
        expect(starts).toHaveLength(1);
        expect(bodyOf(starts[0])).toEqual({
            section: { essentials: ['absorbed'], facets: [] },
            contexts: { facets: [] },
            content: { essentials: [], facets: [] },
        });
        // The pyramid has no endpoint of its own in this panel's vocabulary.
        expect(callsTo('start_essentials_pyramid')).toHaveLength(0);
        // No trailing slash: one would get Django's APPEND_SLASH redirect, not the call.
        expect(String(starts[0][0])).toBe('/testbooks/api/v1/book/a-book/section/main.p1/maintenance/job/start_gather_info');
    });

    it('reads the pyramid status without a force parameter, which is truthy for any value', async () => {
        const wrapper = mountPyramid();
        await tick(box(wrapper, 'gather', 'section', 'absorbed'));
        await flushPromises();

        const reads = callsTo('essentials_pyramid_status');
        expect(reads).toHaveLength(1);
        expect(String(reads[0][0])).toBe('/testbooks/api/v1/book/a-book/section/main.p1/maintenance/essentials_pyramid_status');
    });

    it('does not read the status while nobody is looking at it', async () => {
        mountPyramid();
        await flushPromises();
        expect(callsTo('essentials_pyramid_status')).toHaveLength(0);
    });

    it('prices the tick: the up steps owed, and the own-text summaries a run would rewrite', async () => {
        const wrapper = mountPyramid();
        await tick(box(wrapper, 'gather', 'section', 'absorbed'));
        await flushPromises();

        const cost = wrapper.find('.portal-cost');
        expect(cost.text()).toContain('1 absorb step');
        expect(cost.text()).toContain('0 sections will get a rewritten own-text summary');
        expect(cost.classes()).not.toContain('portal-cost--warn');
    });

    it('removes the absorbed layer alone, without touching digests', async () => {
        const wrapper = mountPyramid();
        await tick(box(wrapper, 'delete', 'section', 'absorbed'));
        await press(wrapper, 'delete');

        const removes = callsTo('maintenance/remove_records');
        expect(removes).toHaveLength(1);
        expect(bodyOf(removes[0])).toEqual({
            section: { essentials: ['absorbed'], facets: [] },
            contexts: { facets: [], include_identified: false },
            content: { essentials: [], facets: [] },
        });
    });

    it('renders the subtree in reading order once the Pyramid block is opened', async () => {
        const wrapper = mountPyramid();
        await wrapper.findAll('sl-details')[2].trigger('sl-show');
        await flushPromises();

        expect(callsTo('essentials_pyramid_status')).toHaveLength(1);

        const rows = wrapper.findAll('.pyramid-row');
        expect(rows.map(r => r.find('.pyramid-row__label').text()))
            .toEqual(['1 A part', '1.1 A chapter', '1.2 Another chapter']);
        // The part is not absorbed yet; its two chapters are.
        expect(rows[0].find('.pyramid-row__chip').text()).toBe('own text only');
        expect(rows[1].find('.pyramid-row__chip').text()).toBe('absorbed');
        expect(wrapper.find('.pyramid-progress-line').text()).toContain('2/3 absorbed');
        expect(wrapper.find('.pyramid-next').text()).toContain('main.p1');
        expect(wrapper.find('.pyramid-legacy').exists()).toBe(false);
    });

    it('warns when the book still holds pre-pyramid summaries a run would rewrite', async () => {
        const legacy = structuredClone(report);
        legacy.sections[1] = { ...legacy.sections[1], own_done: false, legacy: true, flags: ['digest'] };
        answerStatusWith(legacy);

        const wrapper = mountPyramid();
        await wrapper.findAll('sl-details')[2].trigger('sl-show');
        await flushPromises();

        expect(wrapper.find('.pyramid-legacy').text()).toContain('replace');
        expect(wrapper.findAll('.pyramid-row')[1].find('.pyramid-row__chip').text()).toBe('pre-pyramid');
    });

    it('warns that removing a digest takes the absorbed layer and the ancestors with it', async () => {
        const wrapper = mountPyramid();
        expect(wrapper.find('.portal-note').exists()).toBe(false);

        await tick(box(wrapper, 'delete', 'section', 'digest'));

        expect(wrapper.find('.portal-note').text()).toContain('ancestors');
    });
});

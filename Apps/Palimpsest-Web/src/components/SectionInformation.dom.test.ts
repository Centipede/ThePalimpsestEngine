// @vitest-environment jsdom
import { describe, it, expect, beforeAll, beforeEach, vi } from 'vitest';
import { createPinia, setActivePinia } from 'pinia';
import { mount, flushPromises } from '@vue/test-utils';
import type { FindingOccurrence, SectionEssentials, SectionFindings } from '../types/library';
import { useFacetsStore } from '../stores/facets';
import SectionInformation from './SectionInformation.vue';

/**
 * Guards the ordering of the two facet-keyed strips, which the API delivers as plain
 * JSON objects in no particular order. A unit test on facetOrderedEntries covers the
 * comparator; what needs a mount is the template's `v-for` over the sorted tuples,
 * which type-checks whatever order it is handed.
 */

// fetchFacetApplications has no "already loaded" guard and rejects on failure, and
// fetchData awaits it even when the findings come in as a prop - so an unmocked
// apiFetch turns every mount into an unhandled rejection.
vi.mock('../api', () => ({
    apiFetch: vi.fn(async () => ({ ok: true, statusText: 'OK', json: async () => [] })),
}));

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
    // Ids deliberately non-contiguous, so an accidental alphabetical or insertion
    // order cannot pass by coincidence.
    useFacetsStore().facetQueries = [
        { id: 1, name: 'People', machine_name_singular: 'person', machine_name_plural: 'people' },
        { id: 4, name: 'Places', machine_name_singular: 'place', machine_name_plural: 'places' },
        { id: 7, name: 'Times', machine_name_singular: 'time', machine_name_plural: 'times' },
    ] as never;
});

function occurrence(id: number, name: string): FindingOccurrence {
    return {
        id,
        name,
        description: 'desc',
        quote: `quote ${id}`,
        in_block_pi: '1.p',
        on_page: null,
        of_context: null,
        extracted_data: null,
    };
}

function findings(sectionFew: Record<string, FindingOccurrence[]>): SectionFindings {
    return { contexts: {}, section_one: {}, section_few: sectionFew, section_many: {} };
}

/**
 * Stands in for DescriptorPopup, which needs a real anchor and Shoelace's popup.
 * It renders its slot only while `open`, so a test can ask what the one card is
 * showing - and, just as much to the point, that it is showing nothing.
 */
const popupStub = {
    props: ['open'],
    template: '<div v-if="open" class="popup-stub"><slot /></div>',
};

async function mountRecord(
    sectionFew: Record<string, FindingOccurrence[]>,
    essentials: SectionEssentials | null = null,
) {
    const wrapper = mount(SectionInformation, {
        props: {
            machineName: 'a-book',
            sectionPath: 'main.ch1',
            findings: findings(sectionFew),
            essentials,
        },
        global: {
            config: { compilerOptions: { isCustomElement: (tag: string) => tag.startsWith('sl-') } },
            stubs: { DescriptorPopup: popupStub },
        },
    });
    await flushPromises();
    return wrapper;
}

const labels = (wrapper: Awaited<ReturnType<typeof mountRecord>>) =>
    wrapper.findAll('.summary-info-record__tag-label').map(el => el.text());

describe('SectionInformation tag ordering', () => {
    it('orders the tag groups by facet id, not as the payload delivered them', async () => {
        const wrapper = await mountRecord({
            times: [occurrence(1, '44 BC')],
            places: [occurrence(2, 'Rome')],
            people: [occurrence(3, 'Caesar')],
        });

        expect(labels(wrapper)).toEqual(['People:', 'Places:', 'Times:']);
    });

    it('orders the pills within a group by name', async () => {
        const wrapper = await mountRecord({
            people: [occurrence(1, 'Caesar'), occurrence(2, 'brutus'), occurrence(3, 'Ada')],
        });

        expect(wrapper.findAll('.facet-badge').map(el => el.text()))
            .toEqual(['Ada', 'brutus', 'Caesar']);
    });

    it('still shows findings for a facet the store does not know, last', async () => {
        const wrapper = await mountRecord({
            mysteries: [occurrence(1, 'The Unknown')],
            people: [occurrence(2, 'Caesar')],
        });

        expect(labels(wrapper)).toEqual(['People:', 'mysteries:']);
        expect(wrapper.text()).toContain('The Unknown');
    });

    it('reports no information when every bucket is empty', async () => {
        const wrapper = await mountRecord({});
        expect(wrapper.find('.summary-info-record__empty').exists()).toBe(true);
    });
});

/**
 * The two denser digest fields, reachable from the same card the findings pills use.
 * What needs guarding is the shared state: one card, whichever opened it.
 */
describe('SectionInformation summary buttons', () => {
    function essentials(fields: { prose_summary?: string; llm_summary?: string; theme?: string }): SectionEssentials {
        return {
            digest: {
                caption: 'A caption',
                theme: '',
                brief_summary: 'The short one.',
                prose_summary: null,
                llm_summary: null,
                ...fields,
            },
        } as never;
    }

    // The quote inside extracted_data is the descriptor's own, and deliberately not the
    // occurrence-level `quote ${id}` above: only the former belongs in the card.
    function person(id: number, name: string): FindingOccurrence {
        return {
            ...occurrence(id, name),
            extracted_data: { name, role: 'a consul', quote: 'Alea iacta est.' },
        };
    }

    const summaryLabels = (wrapper: Awaited<ReturnType<typeof mountRecord>>) =>
        wrapper.findAll('.summary-info-record__summaries .summary-badge').map(el => el.text());

    const summaryButtons = (wrapper: Awaited<ReturnType<typeof mountRecord>>) =>
        wrapper.findAll('.summary-info-record__summaries .facet-badge-button');

    it('offers a button only for the fields the digest carries', async () => {
        expect(summaryLabels(await mountRecord({}, essentials({ prose_summary: 'Long prose.' }))))
            .toEqual(['Full Summary']);

        expect(summaryLabels(await mountRecord({}, essentials({ llm_summary: 'Dense facts.' }))))
            .toEqual(['Machine Summary']);

        expect(summaryLabels(await mountRecord({}, essentials({
            prose_summary: 'Long prose.',
            llm_summary: 'Dense facts.',
        })))).toEqual(['Full Summary', 'Machine Summary']);
    });

    it('offers nothing for a digest whose denser fields are blank or whitespace', async () => {
        const wrapper = await mountRecord({}, essentials({ prose_summary: '   ', llm_summary: '' }));
        expect(wrapper.find('.summary-info-record__summaries').exists()).toBe(false);
    });

    it('opens the summary in the card and closes it on a second click', async () => {
        const wrapper = await mountRecord({}, essentials({ prose_summary: 'Long prose.' }));
        expect(wrapper.find('.popup-stub').exists()).toBe(false);

        await summaryButtons(wrapper)[0].trigger('click');
        expect(wrapper.find('.popup-stub').text()).toContain('Long prose.');
        expect(summaryButtons(wrapper)[0].attributes('aria-expanded')).toBe('true');

        await summaryButtons(wrapper)[0].trigger('click');
        expect(wrapper.find('.popup-stub').exists()).toBe(false);
    });

    it('renders the summary as markdown', async () => {
        const wrapper = await mountRecord({}, essentials({
            prose_summary: '## Heading\n\n- first\n- second\n\n**bold** text.',
        }));

        await summaryButtons(wrapper)[0].trigger('click');
        const card = wrapper.find('.popup-stub');
        expect(card.findAll('li').map(el => el.text())).toEqual(['first', 'second']);
        expect(card.find('strong').text()).toBe('bold');
        expect(card.text()).not.toContain('##');
    });

    it('swaps the card between a findings pill and a summary rather than stacking them', async () => {
        const wrapper = await mountRecord(
            { people: [person(1, 'Caesar')] },
            essentials({ prose_summary: 'Long prose.' }),
        );

        await wrapper.findAll('.summary-info-record__tag-list .facet-badge-button')[0].trigger('click');
        expect(wrapper.findAll('.popup-stub')).toHaveLength(1);
        expect(wrapper.find('.popup-stub').text()).toContain('a consul');
        expect(wrapper.find('.popup-stub').text()).toContain('Alea iacta est.');

        await summaryButtons(wrapper)[0].trigger('click');
        expect(wrapper.findAll('.popup-stub')).toHaveLength(1);
        expect(wrapper.find('.popup-stub').text()).toContain('Long prose.');
        expect(wrapper.find('.popup-stub').text()).not.toContain('a consul');
        expect(wrapper.findAll('.summary-info-record__tag-list .facet-badge-button')[0].attributes('aria-expanded'))
            .toBe('false');
    });

    it('shows the extracted quote in the card, as a blockquote under the role', async () => {
        const wrapper = await mountRecord({ people: [person(1, 'Caesar')] });

        await wrapper.findAll('.summary-info-record__tag-list .facet-badge-button')[0].trigger('click');
        const quote = wrapper.find('.popup-stub blockquote');
        expect(quote.exists()).toBe(true);
        expect(quote.text()).toBe('Alea iacta est.');
        // The occurrence's own quote field has no business in this card.
        expect(wrapper.find('.popup-stub').text()).not.toContain('quote 1');
    });

    it('counts a digest carrying only a machine summary as information', async () => {
        const wrapper = await mountRecord({}, essentials({ llm_summary: 'Dense facts.' }));
        expect(wrapper.find('.summary-info-record__empty').exists()).toBe(false);
        expect(summaryLabels(wrapper)).toEqual(['Machine Summary']);
    });
});

// @vitest-environment jsdom
import { describe, it, expect, beforeAll, beforeEach, vi } from 'vitest';
import { createPinia, setActivePinia } from 'pinia';
import { mount, flushPromises } from '@vue/test-utils';
import type { FindingOccurrence, SectionFindings } from '../types/library';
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

async function mountRecord(sectionFew: Record<string, FindingOccurrence[]>) {
    const wrapper = mount(SectionInformation, {
        props: {
            machineName: 'a-book',
            sectionPath: 'main.ch1',
            findings: findings(sectionFew),
            essentials: null,
        },
        global: {
            config: { compilerOptions: { isCustomElement: (tag: string) => tag.startsWith('sl-') } },
            stubs: { DescriptorPopup: true },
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

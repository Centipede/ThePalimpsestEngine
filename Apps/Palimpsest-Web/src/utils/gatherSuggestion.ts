import type { FacetExpectation } from '../composables/useFacetExpectations';
import type { PMCompleted } from '../types/library';

/**
 * What the section maintenance panel should have ticked, per level.
 *
 * Shared by both halves of the panel: the Gather side seeds itself from
 * suggestGatherOptions (the work the section still owes) and the Remove side has nothing
 * to suggest, but both drive their "All" master checkbox from relevantOptions (everything
 * the book's facet scheme applies at a level).
 */

export interface GatherGroup {
    essentials: string[];
    facets: string[];
}

/**
 * The mid level carries facets only: there is nothing of the digest/outline kind to
 * cluster, and the grouping of a facet's block findings is the whole of the level.
 */
export interface ContextGatherGroup {
    facets: string[];
}

/** The body the start_gather_info endpoint takes: what to run, per level. */
export interface GatherOptions {
    section: GatherGroup;
    contexts: ContextGatherGroup;
    content: GatherGroup;
}

export function emptyGatherOptions(): GatherOptions {
    return {
        section: { essentials: [], facets: [] },
        contexts: { facets: [] },
        content: { essentials: [], facets: [] },
    };
}

/**
 * The toggle handlers mutate the arrays in place, so a suggestion has to be copied
 * before it is handed to the panel.
 */
export function cloneGatherOptions(options: GatherOptions): GatherOptions {
    return {
        section: { essentials: [...options.section.essentials], facets: [...options.section.facets] },
        contexts: { facets: [...options.contexts.facets] },
        content: { essentials: [...options.content.essentials], facets: [...options.content.facets] },
    };
}

export interface GatherSuggestionInput {
    /** The book's facet applications, resolved by useFacetExpectations. */
    expectations: FacetExpectation[];
    /** The section's own manifest. */
    sectionCompleted: PMCompleted | null | undefined;
    /** One entry per content block of the section, in payload order. */
    blockCompleteds: (PMCompleted | null | undefined)[];
}

/**
 * What this section still owes, as the Gather Info panel's checkbox state.
 *
 * The application scheme says which facets run at which level; the manifests say what
 * has already been done. Suggesting the difference means nothing checked == nothing
 * left to do, and the admin is never asked to re-derive the scheme by hand.
 *
 * Facets outside the scheme for a level are never suggested, though the panel still
 * lists them: gathering a facet at a level it is not applied at stays possible as a
 * deliberate act.
 *
 * 'absorbed' is never suggested either, for the same reason and more sharply: it switches
 * the run to a pyramid walk over this section AND every descendant, which is hours of
 * wall clock and a paid LLM call per step. The panel lists it with the cost of ticking it;
 * what it would cost is not something a seeded checkbox can say.
 */
export function suggestGatherOptions(input: GatherSuggestionInput): GatherOptions {
    const { expectations, sectionCompleted, blockCompleteds } = input;

    const sectionEssentials = sectionCompleted?.essentials ?? [];
    const sectionFacets = sectionCompleted?.facets ?? [];
    // Optional: a manifest written before the field existed omits it.
    const sectionContexts = sectionCompleted?.facet_contexts ?? [];

    // Only blocks the pipeline has touched carry a manifest. A heading or other
    // non-content block never gets one, and nothing in the payload distinguishes the
    // two: content_type's values are unknown to the frontend, and the section's
    // first_real_content / last_real_content are ids that ContentBlock does not carry.
    // Ignoring manifest-less blocks is therefore the only safe reading. The cost is
    // that an interrupted run can leave content-level work looking done.
    const knownBlocks = blockCompleteds.filter((c): c is PMCompleted => !!c);
    // A section with no content blocks at all is owed no content-level work. Keep that
    // apart from a section whose blocks exist but have not been processed yet.
    const hasBlocks = blockCompleteds.length > 0;
    const nothingProcessed = hasBlocks && knownBlocks.length === 0;

    const options = emptyGatherOptions();

    // Essentials have no application scheme to read: EssentialApplication exists in the
    // types but is never fetched, and is meant for a future with many more essentials.
    // Section carries both; content carries digest only, since BlockEssentials.outline
    // is still marked for future use. 'absorbed' is a third section-level essential and
    // is deliberately absent here - see the note above.
    for (const key of ['digest', 'outline']) {
        if (!sectionEssentials.includes(key)) options.section.essentials.push(key);
    }
    if (hasBlocks && (nothingProcessed || knownBlocks.some(c => !(c.essentials ?? []).includes('digest')))) {
        options.content.essentials.push('digest');
    }

    for (const exp of expectations) {
        const plural = exp.facet.machine_name_plural;

        if (exp.expectsSection && !sectionFacets.includes(plural)) {
            options.section.facets.push(plural);
        }

        // Content-level work spans two records: the per-block findings in each block's
        // own manifest, and the clustering of those into FindingContexts, which only
        // the section records. Either one missing leaves work to do - but they are not
        // the same work, and since the mid level exists the cheaper half can be asked
        // for alone. A block still missing its findings needs the extraction, which
        // clusters what it finds on the way; findings already in every block need the
        // clustering only, and re-running extraction for it would be waste.
        if (exp.expectsContexts && hasBlocks) {
            const clustered = sectionContexts.includes(plural);
            const foundInEveryBlock =
                !nothingProcessed && knownBlocks.every(c => (c.facets ?? []).includes(plural));

            if (!foundInEveryBlock) {
                options.content.facets.push(plural);
            } else if (!clustered) {
                options.contexts.facets.push(plural);
            }
        }
    }

    return options;
}

/**
 * Everything the book's facet scheme applies at each level - what the panel's "All"
 * master checkbox means.
 *
 * Deliberately reads no manifest and does not ask whether the section has content blocks
 * of its own: both maintenance endpoints apply to the addressed section plus all of its
 * descendants, so a chapter node that holds nothing but subsections is still a legitimate
 * target. That cascading case - regrouping a whole set of chapters at once - is the one
 * the mid level was added for.
 *
 * Distinct from suggestGatherOptions, which seeds the Gather side with what is still
 * owed. This is every box that level has a reason to offer.
 */
export function relevantOptions(expectations: FacetExpectation[]): GatherOptions {
    const options = emptyGatherOptions();

    options.section.essentials.push('digest', 'outline');
    // Content carries digest only: BlockEssentials.outline is marked for future use.
    options.content.essentials.push('digest');

    for (const exp of expectations) {
        const plural = exp.facet.machine_name_plural;
        if (exp.expectsSection) options.section.facets.push(plural);
        if (exp.expectsContexts) {
            options.contexts.facets.push(plural);
            options.content.facets.push(plural);
        }
    }

    return options;
}

/** True when a gather would do nothing. */
export function isGatherOptionsEmpty(options: GatherOptions): boolean {
    return (
        options.section.essentials.length === 0 &&
        options.section.facets.length === 0 &&
        options.contexts.facets.length === 0 &&
        options.content.essentials.length === 0 &&
        options.content.facets.length === 0
    );
}

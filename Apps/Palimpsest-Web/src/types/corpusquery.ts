// The corpus query vocabulary, as the frontend states it.
//
// **This file and Apps/Palimpsest/server/vault/tools/corpus/types.py are two
// statements of one vocabulary.** A kind added, removed or renamed in one is a
// change in both; see Documentation/Planning/GraphMethodology.md section 6. The
// drift that document recorded is corrected below, with one exception that is
// marked where it sits.

export type OperatorKind =
    | 'sequence'
    | 'union'
    | 'intersection'
    | 'conversion'
    | 'representation'
    | 'picking'
    | 'search_postgres_fts'
    | 'search_fuzzy_search'
    | 'search_semantic_vector';

export type ObjectKind =
    | 'author'
    | 'book'
    | 'section'
    | 'segment'
    | 'content'
    | 'section_inforecord'
    | 'segment_inforecord'
    | 'content_inforecord'
    | 'qa'
    | 'conversation'
    | 'conversation_turn'
    | 'article'
    | 'entity'
    // **The backend does not know 'topic'.** A graph naming it fails validation
    // server-side, so this member and PickedTopic below are a frontend-only
    // vocabulary. Whether topics become a pickable kind is an open decision, and
    // the member is left in place rather than removed quietly while it is open.
    | 'topic'
    | 'searchblock';

export type DataKind = 'entitylists' | 'querysets';

export type ConversionKind = 'self' | 'children' | 'descendants' | 'parent' | 'ancestors';

export interface ConversionOperator {
    op_kind: 'conversion';
    conversion?: ConversionKind;
    input_types: ObjectKind[];
    output_type: ObjectKind;
}

export interface RepresentationOperator {
    op_kind: 'representation';
    representation?: DataKind;
}

export type PickStrategy = 'include' | 'exclude';

export type PickExpansion = 'self' | 'children' | 'descendants';

export type PickProperties =
    | 'section_representation_v1'
    | 'section_summaries_v1'
    | 'section_entities_v1'
    | 'contents'
    | 'contents_summaries_v1'
    | 'contents_entities_v1';

export interface PickedAuthor {
    obj_kind: 'author';
    id: number;
    abbrev: string;
}

export interface PickedBook {
    obj_kind: 'book';
    id: number;
    abbrev: string;
    machine_name: string;
    author_abbrev?: string | null;
}

export interface PickedSection {
    obj_kind: 'section';
    id: number;
    path_full: string;
    path_coded: string;
    book_abbrev?: string | null;
    author_abbrev?: string | null;
}

/** Frontend-only: the backend rejects a picked topic. See ObjectKind. */
export interface PickedTopic {
    obj_kind: 'topic';
    id: number;
    name: string;
    path: string;
}

export type PickedObject = PickedTopic | PickedAuthor | PickedBook | PickedSection;

export interface PickingStep {
    strategy: PickStrategy;
    expansion?: PickExpansion;
    properties?: PickProperties;
    selection: PickedObject[];
}

export interface PickingOperator {
    op_kind: 'picking';
    steps: PickingStep[];
}

export interface SearchOperatorBase {
    input_types: ObjectKind[];
    output_type: ObjectKind;
    num_results?: number | null;
    incl_n_before?: number | null;
    incl_n_after?: number | null;
}

export interface SearchPostgresFTS extends SearchOperatorBase {
    op_kind: 'search_postgres_fts';
    fts_style?: 'plain' | 'phrase' | 'raw' | 'websearch';
    query: string;
}

export interface SearchFuzzySearch extends SearchOperatorBase {
    op_kind: 'search_fuzzy_search';
    query: string;
    within_levenshtein_dist?: number;
}

export interface SearchSemanticVector extends SearchOperatorBase {
    op_kind: 'search_semantic_vector';
    query: string;
    embedding_model?: 'openai_embed' | null;
}

export interface SequenceOperator {
    op_kind: 'sequence';
    group_name?: string;
    group_purpose?: string;
    operators: OperatorNode[];
}

export interface UnionOperator {
    op_kind: 'union';
    group_name?: string;
    group_purpose?: string;
    operators: OperatorNode[];
}

export interface IntersectionOperator {
    op_kind: 'intersection';
    group_name?: string;
    group_purpose?: string;
    operators: OperatorNode[];
}

export type OperatorNode =
    | SequenceOperator
    | UnionOperator
    | PickingOperator
    | IntersectionOperator
    | ConversionOperator
    | RepresentationOperator
    | SearchPostgresFTS
    | SearchFuzzySearch
    | SearchSemanticVector;

export interface EntityListsData {
    data_kind: 'entitylists';
    author_ids?: number[];
    book_ids?: number[];
    section_ids?: number[];
    segment_ids?: number[];
    content_ids?: number[];
    section_inforecord_ids?: number[];
    segment_inforecord_ids?: number[];
    content_inforecord_ids?: number[];
    qa_ids?: number[];
    conversation_ids?: number[];
    conversation_turn_ids?: number[];
    article_ids?: number[];
    entity_ids?: number[];
    searchblock_ids?: number[];
    // Frontend-only, like the 'topic' member of ObjectKind above.
    topic_ids?: number[];
}

/**
 * A queryset wire, as something to draw.
 *
 * **Rows never arrive here.** A Django queryset cannot cross the wire, and this
 * interface exists because a graph travelling back to the UI is rendered as
 * boxes and lines showing what happened underneath -- a queryset wire is part of
 * that picture, and it needs a shape to be drawn from.
 *
 * So each kind is described rather than carried. The one distinction the drawing
 * must preserve is the backend's: `null` means **no scope of this kind was
 * given**, and `{present: true, count: 0}` means **a scope of this kind, and it
 * is empty**. Those are different answers -- the search operators branch on
 * exactly that difference -- and an operator view that draws them the same way
 * hides the thing a reader most needs to see.
 */
export interface QuerysetWire {
    present: boolean;
    /** How many rows, where the backend counted them. Absent is not zero. */
    count?: number;
}

export interface QuerysetsData {
    data_kind: 'querysets';
    author_qs?: QuerysetWire | null;
    book_qs?: QuerysetWire | null;
    section_qs?: QuerysetWire | null;
    segment_qs?: QuerysetWire | null;
    content_qs?: QuerysetWire | null;
    section_inforecord_qs?: QuerysetWire | null;
    segment_inforecord_qs?: QuerysetWire | null;
    content_inforecord_qs?: QuerysetWire | null;
    qa_qs?: QuerysetWire | null;
    conversation_qs?: QuerysetWire | null;
    conversation_turn_qs?: QuerysetWire | null;
    article_qs?: QuerysetWire | null;
    entity_qs?: QuerysetWire | null;
    searchblock_qs?: QuerysetWire | null;
}

export type DataNode = EntityListsData | QuerysetsData;
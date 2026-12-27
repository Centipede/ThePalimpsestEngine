import type { CandidateCounts } from './identityMatches';

import type {ConversationRef, QuestionAnswerRef, StudyNoteRef} from './study';


export interface Topic {
    id: number;
    path: string;
    library_code: string | null;
    name: string;
    prose_description: string | null;
    parent: number | null;
    children: Topic[];
    facet_applications: FacetApplication[];
}

export interface Author {
    id: number;
    full_name: string;
    abbrev: string;
}

export interface Book {
    id: number;
    title: string;
    abbrev: string;
    language: string;
    published: string;
    machine_name: string;
    thumbnail_url?: string;
    thumbnail_local?: string;
    authors: unknown[];
    organizations: unknown[];
    physical_properties: Record<string, unknown>;
    by_author: number;
    by_author1: number | null;
    by_author2: number | null;
    by_author3: number | null;
    /**
     * Every author of the book. The by_author/by_author1..3 quartet above is the
     * older, positional form of the same relation and is still read elsewhere;
     * prefer this one via bookAuthorIds() in utils/bookGrouping.ts.
     */
    by_authors: number[];
    topics: number[];
    facet_applications: FacetApplication[];
    facet_applications_cascaded: FacetApplication[];
    question_answers?: QuestionAnswerRef[];
    conversations?: ConversationRef[];
    studynotes?: StudyNoteRef[];
}

export interface PageInfo {
    first_page: {
        id: number;
        page_name: string;
        page_number?: number;
    }
    first_content: {
        id: number;
    }
    last_page: {
        id: number;
        page_name: string;
        page_number?: number;
    }
    last_content: {
        id: number;
    }
}

export interface Section {
    id: number;
    path_id: string;
    path_full: string;
    path_coded?: string;
    title_text: string;
    order_key: number;
    level_type: unknown | null;
    subsections: Section[] | null;
    question_answers?: QuestionAnswerRef[];
    conversations?: ConversationRef[];
    studynotes?: StudyNoteRef[];
    pageinfo?: PageInfo | null;
    ancestors?: Section[] | null;
    info?: {
        processing_manifest?: ProcessingManifest;
    };
}

export interface Flow {
    name: string;
    properties: {
        name: string;
        section_default_names: string[];
        flow_section_structure: string[];
    };
    tree?: Section;
}

export interface BlockDigest {
    caption: string;
    theme: string;
    prose_summary: string | null;
    brief_summary: string | null;
    llm_summary: string | null;
}

export interface BlockEssentials {
    digest?: BlockDigest;
    outline?: any; // Future use
}

export interface BlockFindings {
    occurrences: FindingOccurrence[];
}

export interface ContentBlock {
    path_id: string;
    content_type: string;
    content_text: string;
    content_json: any;
    essentials?: BlockEssentials;
    findings?: BlockFindings;
    info?: {
        processing_manifest?: ProcessingManifest;
        emphases?: ContentEmphasis[];
    };
    pageinfo?: PageInfo | null;
}

export interface ContentEmphasis {
    color: string;
    fragment: string;
}

export interface BackgroundJobStatus {
  // The six the runner dispatches on, in its own order. `section_digest_essentials` was
  // listed here and exists nowhere; `section_find_facets` was live and missing.
  phase:
    | 'blocks_summarize'
    | 'blocks_find_facets'
    | 'section_cluster_findings'
    | 'section_find_facets'
    | 'section_essentials'
    | 'section_essentials_pyramid';
  // Null until the phase has something left to do, so always guard before reading .length.
  remaining_facets: string[] | null;
  remaining_blocks: string[] | null;
  /**
   * Pyramid phase only: step key ('down:main.p2' / 'up:main.p2') to how many times it has
   * been tried. The cap is 3, after which the step is abandoned and counted in the status
   * report's steps_abandoned. Absent on every other phase.
   */
  pyramid_attempts?: Record<string, number>;
}

/**
 * Why the runner gave up on a job. Null for every ordinary release and on every row the
 * old worker left behind.
 *
 * Typed as a union plus string because the vocabulary is the server's to extend - the
 * column has no database constraint - and an unknown slug must still arrive and be
 * shown rather than narrowed away. describeStopReason() is what turns one into words.
 */
export type JobStopReason = 'no_progress' | 'resume_limit' | (string & {});

export interface BackgroundJob {
  id: number;
  in_section: string;
  // started_at/stopped_at are the thread's grip on the job: started and not stopped means a
  // thread is working on it right now. finished_at is set only when the job is done for good.
  started_at: string | null;
  stopped_at: string | null;
  finished_at: string | null;
  // Stopping is what releasing a slice does, so stopped_at alone cannot say whether anything
  // will come back to this job. This is what does: set only when the runner has given up.
  stopped_reason: JobStopReason | null;
  gather_info_status: BackgroundJobStatus;
  /**
   * The identity scan's per-section cursor: which of this section's unidentified contexts
   * are still owed an answer. Empty for a gather-info job, and null before the runner has
   * first looked inside the section - the seeding is lazy, so "not yet counted" and "none
   * left" are deliberately different values.
   */
  match_identity_status: { remaining_context_ids?: number[] | null } | null;
}

/**
 * An identity scan's own state, which is on the *task* and not on its jobs: a triage batch
 * spans several of them, since the dossier travels once and the questions ride on it, so
 * there is no one job a slice of a scan belongs to.
 */
export interface MatchIdentityState {
  /** 'build_dossier' before there is anything to match against, then 'scanning', then 'dormant'. */
  phase?: 'build_dossier' | 'scanning' | 'dormant' | (string & {});
  /** Why it parked, or that it has looked everywhere within reach. Written for a person to read. */
  note?: string | null;
  frontier?: { seed_section_pf?: string; radius?: number; exhausted?: boolean };
  /** Set when a slice could not do its work; the runner leaves the scan alone until then. */
  retry_not_before?: string | null;
}

export interface BackgroundTask {
  id: number;
  // 'translate' is the old worker's third goal, kept because its rows are still in the
  // table. Typed as a union plus string for the same reason as JobStopReason: the column
  // has no database constraint and an unknown goal must still arrive and be shown.
  goal: 'translate' | 'gather-info' | 'match-identity' | (string & {});
  title: string | null;
  language_target: string;
  /** Who the scan is looking for. Null for every other goal; a scan has no title. */
  identity_name: string | null;
  /** The scan's state. Empty for every other goal. */
  match_identity: MatchIdentityState | null;
  /** When the runner last took a slice of this task, which for a scan is the whole of "is anything happening". */
  last_sliced_at: string | null;
  /**
   * The gather-info phases the server's runner can actually walk. A fact about the server,
   * sent on every task: while it is empty, a gather-info task's jobs are genuinely queued
   * and nothing will pick them up, and the panel should say so rather than showing rows
   * that never start.
   */
  implemented_phases: string[];
  jobs: BackgroundJob[];
}

// A descriptor for extraced_data in time facets (section_one data)
export interface CentralTimePeriod {
    interval_years: number[][];
    specific_years: number[];
    full_description: string;
    brief_description: string;
    specific_full_dates: string[];
}

// A descriptor for extraced_data in place facets (section_one data)
export interface CentralGeographicalArea {
    placenames: string[];
    full_description: string;
    brief_description: string;
}

// A descriptor for extracted_data in name/role/description facets (section_few data)
export interface NameRoleText {
    name: string;
    role: string;
    /** One quote from the text, picked by the extraction as the most telling. */
    quote?: string;
    full_description: string;
}

export interface ParagraphSegment {
    ranges: string[];
    caption: string;
    description: string;
    keywords: string[];
}

export interface ParagraphSegments {
    paragraph_segments: ParagraphSegment[];
}

export interface PMLogEntry {
    when: string; // ISO datetime string
    notes: Record<string, any>;
    errors: string[];
}

export interface PMCompleted {
    /** machine_name_plural: every enabled section_one/few/many variant ran without error */
    facets: string[];
    /** machine_name_plural: block findings in this section are clustered into FindingContexts */
    facet_contexts?: string[];
    /** 'digest' / 'outline' / 'absorbed' (sections only; blocks carry 'digest' alone) */
    essentials: string[];
}

export interface ProcessingManifest {
    completed: PMCompleted;
    log: PMLogEntry[];
}

/**
 * The same five prose fields twice over, since the essentials pyramid.
 *
 * The unprefixed five are the final values: once absorbed_at is set they describe the
 * section AND everything beneath it, and the backend guarantees they are written as a
 * complete set. The own_* five are what the section's own text alone established; an
 * absorb never overwrites them, which is what makes the upward step re-runnable. They
 * are optional because only the section info/ payload carries them - the structure
 * payloads leave them out deliberately, to avoid a second copy of every summary.
 */
export interface EssentialDigest {
    id: number;
    in_book_mn: string | null;
    in_section: number | null;
    in_section_pf: string | null;
    caption: string;
    theme: string;
    prose_summary: string | null;
    brief_summary: string | null;
    llm_summary: string | null;
    /** When the five final fields were last made to stand for the whole subtree; null = this section only. */
    absorbed_at?: string | null;
    own_caption?: string | null;
    own_theme?: string | null;
    own_prose_summary?: string | null;
    own_brief_summary?: string | null;
    own_llm_summary?: string | null;
}

export interface EssentialOutline {
    id: number;
    in_book_mn: string | null;
    in_section: number | null;
    in_section_pf: string | null;
    segments: ParagraphSegments | null;
}

export interface EssentialApplication {
    id: number;
    book: number | null;
    with_topics: number[];
    use_section_digest: boolean;
    use_section_outline: boolean;
}

export interface FacetApplication {
    id: number;
    /** A switched-off application: present in the payload, counts for nothing. */
    disable: boolean;
    facet: number | null;
    book: number | null;
    topic: number | null;
    use_section_one: boolean;
    use_section_few: boolean;
    use_section_many: boolean;
    use_segment_one: boolean;
    use_segment_few: boolean;
    use_segment_many: boolean;
    use_content_all: boolean;
    render_method: { method: 'time_period' | 'geographical_area' | 'name_role_text' } | null;
}

export type ProvidedQueryData = 'full_text' | 'summary' | 'findings';

/**
 * Represents a site-wide facet of interest that the system can query for automatically.
 */
export interface FacetQuery {
    id: number;
    name: string;
    machine_name_singular: string;
    machine_name_plural: string;
    symbol: string;
    prose_description: string | null;
    query_block: Record<string, any> | null;
    query_section_one: Record<string, any> | null;
    query_section_few: Record<string, any> | null;
    query_section_many: Record<string, any> | null;
    query_data: ProvidedQueryData;
    schema_scratchpad: string | null;
    schema_section_one: Record<string, any> | null;
    schema_section_few: Record<string, any> | null;
    schema_section_many: Record<string, any> | null;
    // Stats included when ?stats=1 is used
    occurrences_count?: number;
    contexts_count?: number;
}

/**
 * Represents an identity found for a facet, typically linked to Wikidata/Wikipedia.
 */
export interface FoundIdentity {
    id: number;
    of_facet: number | FacetQuery | null;
    wikidata_qid: string;
    wikipedia_url: string | null;
    wikimedia_url: string | null;
    name: string;
    properties: Record<string, any> | null;
    articles: any[];
    /** When the identity match scan last rebuilt the two summaries below. */
    dossier_built_at?: string | null;
    /**
     * The dossier: dense LLM summaries the identity-match scan reasons against.
     * Present only when the request asked for `include_dossier=1`, which is why both
     * are optional - most payloads carrying a FoundIdentity do not ask.
     */
    llm_wikipedia?: string | null;
    llm_corpus?: string | null;
}

/**
 * Represents a specific mention of a finding in a content block.
 */
export interface FindingOccurrence {
    id: number;
    name: string;
    description: string;
    quote: string;
    in_block_pi: string;
    on_page: number | null;
    of_facet?: string;
    of_context: number | null;
    extracted_data: Record<string, any> | null;
    /** Which pass found it - 'content' for a per-paragraph scan. Display only. */
    scope?: string;
}

/**
 * Represents a grouped finding within a section.
 */
export interface FindingContext {
    id: number;
    name: string;
    of_facet?: string;
    of_identity: FoundIdentity | null;
    occurrences: FindingOccurrence[];
    /**
     * How many identity-match candidates the background scan is holding for this
     * finding - the `(3/72)` chip beside its name.
     *
     * Absent on payloads that were not asked for findings, and null when the scan has
     * nothing: the chip renders nothing in either case, so a section the scan has not
     * reached looks exactly as it did before this existed.
     */
    candidate_counts?: CandidateCounts | null;
}

export interface ActiveFindingContext {
    context: FindingContext;
    color: string;
}

/**
 * Grouped findings by facet (e.g., "people", "places").
 */
export type FindingContextMap = Record<string, FindingContext[]>;

export type FindingOccurrenceMap = Record<string, FindingOccurrence[]>;

export interface SectionFindings {
    contexts: FindingContextMap;
    section_one: FindingOccurrenceMap;
    section_few: FindingOccurrenceMap;
    section_many: FindingOccurrenceMap;
}

export interface SectionEssentials {
    digest?: EssentialDigest;
    outline?: EssentialOutline;
}

export interface SectionDetail extends Section {
    title_html: string;
    of_book: number;
    number_code: string;
    pure_title: string;
    content_hints: {
        category: string;
        ignore_in_search: boolean;
    };
    first_real_content: number;
    last_real_content: number;
    full_path_coded?: string;
    findings?: SectionFindings | null;
    essentials?: SectionEssentials | null;
}

export interface SegmentInfo {
    summary: Record<string, unknown>;
    queries: Record<string, unknown>;
    processing_manifest?: ProcessingManifest;
}

export interface CoverageSpec {
    paragraph_first?: number;
    paragraph_last?: number;
    character_first?: number;
    character_last?: number;
}

export interface Segment {
    id: number;
    path: string;
    order_key: string;
    path_id: string;
    in_section: number;
    coverage_spec: CoverageSpec;
    is_root: boolean;
    is_leaf: boolean;
    is_fractional: boolean;
    is_contiguous: boolean;
    info: SegmentInfo;
    subsegments: Segment[];
}

export interface SectionContentResponse {
    section: SectionDetail;
    contents: ContentBlock[];
    segments: Segment[];
}

export interface SectionInformationResponse {
    essentials: SectionEssentials | null;
    findings: SectionFindings;
}

/**
 * GET maintenance/essentials_pyramid_status - the free, pollable preview of an essentials
 * pyramid run over a section and its descendants. Read-only and no LLM call, which is why
 * it is safe to open a panel on; every step it reports as remaining, by contrast, is one
 * paid call.
 */
export interface PyramidTotals {
    sections: number;
    with_text: number;
    /** No text and no subsections: can never be absorbed, so never a denominator. */
    vacuous: number;
    own_done: number;
    absorbed_done: number;
    steps_total: number;
    /** The number of LLM calls a run started now would make. */
    steps_remaining: number;
    /** Steps that failed three times and were given up on. */
    steps_abandoned: number;
}

export interface PyramidSectionRow {
    path_full: string;
    /** Number and title, ready to print: '6.4.3 The impeachment'. */
    label: string;
    depth: number;
    has_text: boolean;
    /** Direct subsections; 0 = leaf, and a leaf is owed no upward step. */
    children: number;
    vacuous: boolean;
    digest: boolean;
    own_done: boolean;
    /** A pre-pyramid summary that a run will rewrite: the adopt command has not been run. */
    legacy: boolean;
    absorbed_done: boolean;
    absorbed_at: string | null;
    /** What the processing manifest records as finished: 'digest', 'outline', 'absorbed'. */
    flags: string[];
    /** Always 0 from this endpoint; live counts are the job's pyramid_attempts. */
    attempts: number;
}

export interface PyramidStatusReport {
    root: string;
    book: string;
    force: boolean;
    /** What the report was computed for - always ['digest', 'outline'] from this endpoint. */
    needs: string[];
    totals: PyramidTotals;
    /** 'down:<path_full>' / 'up:<path_full>', or null when nothing is owed. */
    next_step: string | null;
    /** The subtree in reading order (depth-first, pre-order), so depth indents directly. */
    sections: PyramidSectionRow[];
}

export interface BookStructure {
    book: Book;
    flows: Flow[];
}

export interface Highlight {
    start: number;
    end: number;
    color: string;
    distance: number;
}

export interface TextSegment {
    start: number;
    end: number;
    highlights: Highlight[];
    mixedColor?: string;
}



export type SearchStyle = 'plain' | 'phrase' | 'raw' | 'websearch';

export interface SearchHit {
  in_book: number;
  by_author: number;
  in_section: {
    id: number;
    path_full: string;
    path_coded: string;
    title: string;
    ancestors?: Section[] | null;
  };
  in_block?: number;
  in_block_pi?: string;
  on_page: number;
  published: string | null;
  book_thumbnail_url: string | null;
  html_highlighted: string;
  rank: number;
}

export interface SearchResponse {
  hits: SearchHit[];
}

export interface SurroundingContentItem {
  index: number;
  content: ContentBlock | null;
}

export type SurroundingContentResponse = SurroundingContentItem[];

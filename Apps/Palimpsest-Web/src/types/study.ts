import type {OperatorNode} from "./corpusquery.ts";

export type ConversationGoal = 'C' | 'ST' | 'TWB';


export interface BaseRef {
  id?: number;
  is_pinned: boolean;
  order_key: number;
  title?: string;
  in_book: number | null;
  in_book_mn: string | null;
  on_page: number | null;
  in_section: number | null;
  in_section_pf: string | null;
  in_block: number | null;
  in_block_pi: string | null;
}

export interface SearchMetadataSection {
  id: number;
  path_full: string;
  title_text: string;
  full_path_coded: string;
}

export interface SearchMetadata {
  book_id: number;
  book_title: string;
  book_machine_name: string;
  sections: SearchMetadataSection[];
  page_ranges?: string;
  owner_section?: SearchMetadataSection;
}

export interface Conversation {
  id: number;
  owned_by: number | null;
  title: string | null;
  article: string;
  goal: ConversationGoal;
  system_prompt: string | null;
  model: string | null;
  query_latest?: OperatorNode | null;
  conversation_history: Record<string, any>;
  metadata: SearchMetadata;
  context_dense: string | null;
  created_at: string;
  updated_at: string;
  turns?: ConversationTurn[];
  references?: ConversationRef[];
}

export interface ConversationTurn {
  id: number;
  of_conversation: number;
  system_prompt: string | null;
  model: string | null;
  query?: OperatorNode | null;
  question: string;
  question_note: string | null;
  question_summary: string | null;
  answer: string;
  answer_note: string | null;
  answer_summary: string | null;
  created_at: string;
  updated_at: string;
}

export interface ConversationRef extends BaseRef {
  of_conversation: number;
}

export interface QuestionAnswer {
  id: number;
  of_studynote: number | null;
  owned_by: number | null;
  is_canned: boolean;
  title: string;
  query?: OperatorNode | null;
  question: string | null;
  question_note: string | null;
  answer: string | null;
  answer_note: string | null;
  metadata?: SearchMetadata;
  references?: QuestionAnswerRef[];
}

export interface QuestionAnswerRef extends BaseRef {
  of_questionanswer: number;
}

export interface AskCorpusRequest {
  expression: string | null;
  style: string;
  question: string;
  system_prompt: string;
  num_results?: number;
  /** Which language model answers. The backend falls back to its own default. */
  model?: string;
  graph: OperatorNode;
}

export interface CorpusHit {
  book_id: number | null;
  page_name: string;
  sb_id: number;
  sb_text: string;
  sb_text_highlighted: string;
  rank: number;
}

export interface AskCorpusResponse {
  answer: string;
  answer_html: string;
  hits: CorpusHit[];
  qa_id: number;
}

export interface ConverseCorpusRequest {
  graph: OperatorNode;
  question: string;
  system_prompt?: string;
  num_results?: number;
  /** Which language model answers. The backend falls back to its own default. */
  model?: string;
}

export interface ConverseCorpusResponse {
  answer: string;
  answer_html: string;
  hits: CorpusHit[];
  conversation_id: number;
}

export interface StudyNote {
  id: number;
  owned_by: number | null;
  title: string;
  content_md: string;
  created_at?: string;
  updated_at?: string;
  references?: StudyNoteRef[];
  searchhits_simple?: NoteSearchHitSimple[];
}

export interface StudyNoteRef extends BaseRef {
  of_studynote: number;
}

export interface NoteSearchHitSimple {
  id: number;
  of_studynote: number;
  full_text: string;
  in_book: number | null;
  in_part: number | null;
  in_lscontent: number | null;
  location_path: string;
  search_details: Record<string, any>;
}

// Wire shapes of the engine's REST surface (canongraph/server.py `_rest_*`), as the app reads them.
// Optional fields are optional on the wire too: the engine omits keys it has nothing to say about,
// and a UI that treats a missing key as `false`/`0` states something the engine never claimed.

export interface Mention {
  id: string;
  name: string;
  type?: string | null;
  /** engine: "evidence" (cited by an accepted fact in this chunk) | "linked" (document link) | … */
  source?: string;
  /** character spans of the mention INSIDE the passage text */
  spans?: [number, number][];
  /** set by the APP, never the engine: matched by name because the engine sent no mentions */
  inferred?: boolean;
  /** 2.1: how the fact that cites this entity got into the graph */
  trust?: Trust | null;
}

/** The local model's adjudication of a conflict (Phase 5b). Advisory — never a decision. */
export interface Advice {
  verdict?: string;
  explanation?: string;
  text?: string;
  summary?: string;
  question?: string;
  against?: string;
  property?: string;
  values?: unknown[];
  quotes?: { side: string; verified: boolean; quote?: string | null }[];
  related_proposals?: string[];
  model_id?: string;
  advised_at?: string;
  count?: number;
}

export interface MatchedTerm {
  term: string;
  start: number;
  end: number;
}

// ---- 2.6 document dates ------------------------------------------------------------------------

export type DatePrecision = "day" | "month" | "quarter" | "half" | "year";
export type DateBasis = "metadata_created" | "metadata_modified" | "title" | "filename" | "text" | "user";

/** The compact date a passage / fact / evidence row carries: when its SOURCE document is "as of". */
export interface DocDateLite {
  label: string;
  display: string;
  precision: DatePrecision;
  basis?: DateBasis | string;
}

export interface DateCandidate {
  basis: DateBasis | string;
  label: string;
  display: string;
  precision: DatePrecision;
  evidence?: string;
  rejected?: string;
}

/** A document's one authoritative "as of" date (null everywhere = undated). */
export interface DocDate extends DocDateLite {
  basis: DateBasis | string;
  basis_text?: string;
  explain?: string;
  from_month?: number;
  to_month?: number;
  day?: string;
  fiscal?: string;
  evidence?: string;
  note?: string;
  corroborated_by?: { basis: string; display: string; evidence?: string };
  candidates?: DateCandidate[];
  computed?: boolean;
  /** present when a person corrected the date: what the resolver had said */
  automatic?: DocDateLite | null;
  by?: string;
  at?: string;
}

/** "older — may be out of date": far behind the newest documents about the same things. */
export interface Older {
  months_behind: number;
  sentence: string;
  newest: { doc_id: string; display: string };
  about?: string;
}

export interface DocDateResult {
  doc_id: string;
  as_of: DocDate | null;
  older: Older | null;
}

/** One ranked passage from POST /api/v1/search. Citation fields are flat on the passage. */
export interface Passage {
  text: string;
  score: number;
  source?: string | null;
  mentions: Mention[];
  age_days?: number | null;
  doc_id?: string | null;
  document_version_id?: string | null;
  chunk_id?: string | null;
  page?: number | null;
  heading_path?: string | null;
  char_start?: number | null;
  char_end?: number | null;
  /** true only when the span was verified against the live document body */
  cited?: boolean;
  rrf_score?: number;
  /** engine-side lexical matches inside `text` (preferred over client-side term marking) */
  matched_terms?: MatchedTerm[];
  /** present when the graph arm contributed: its rank, score and the entities it walked */
  graph_arm?: { rank: number; score: number; via: string[] } | null;
  graph_score?: number;
  /** 2.3: this passage states one side of an OPEN conflict — the other side, to show beside it */
  disputed?: import("./conflicts").Disputed[];
  /** 2.6: the source document's "as of" date, and the older badge sentence when it is badged */
  as_of?: DocDateLite | null;
  older?: string | null;
}

export interface SearchResponse {
  query: string;
  passages: Passage[];
  notice?: string;
  reranked?: boolean;
  note?: string;
  top_k_capped?: number;
  graph?: { seeds: string[]; reached: number; arm_candidates: number };
  /** 2.1: a table answered this (numeric/aggregate question) */
  table_result?: TableResult | null;
}

// ---- answer (Phase 5b contract) --------------------------------------------------------------

export interface AnswerSentence {
  text: string;
  /** 1-based passage numbers */
  citations: number[];
  grounded: boolean;
  issues?: string[];
  overlap?: number;
}

export interface AnswerResponse {
  answer: {
    sentences: AnswerSentence[];
    insufficient: boolean;
    model_id: string | null;
    /** 2.6: 1-based passage numbers whose source is badged older */
    older_citations?: number[];
  } | null;
  reason?: string;
  passages: Passage[];
  graph?: SearchResponse["graph"];
  timings?: Record<string, number>;
  reranked?: boolean;
  /** 2.1: a table answered this (numeric/aggregate question) */
  table_result?: TableResult | null;
}

export interface MemoryRow {
  name: string;
  default_write_target?: boolean;
  entities: number | null;
  relationships: number | null;
  documents: number | null;
  error?: string;
  /** cg249: the sample project (invented data) */
  sample?: boolean;
  /** cg344: "closed" on the project map: left out of the project dropdown (a display fact only) */
  status?: "closed";
}

export interface MemoryStatus {
  version?: string;
  profile?: { name: string; backend?: string; topology_path?: string; data_dir?: string };
  ready?: boolean;
  readiness?: Record<string, unknown>;
  memories: MemoryRow[];
  capture?: { last?: unknown; pending_inbox?: number; config?: Record<string, unknown> };
  token_savings_session?: { saved_tokens?: number; recalls?: number };
  /** Not sent by today's engine. Rendered by Settings → AI when a future engine adds it. */
  models?: Record<string, ModelStatus>;
}

export interface ModelStatus {
  status: string;
  detail?: string;
  bytes?: number;
}

export interface ProfilesResponse {
  active: string | null;
  profiles: { name: string; topology?: string; active: boolean; counts?: Record<string, number | null> }[];
}

export interface Template {
  name: string;
  types: string[];
  described: boolean;
  summary?: string;
}

export interface ClientRow {
  client: string;
  wired: boolean;
  path?: string | null;
}

/** What `cg_open_desktop_agent` answers. */
export interface DesktopOpenResult {
  agent: string;
  opened: boolean;
  copied: boolean;
  /** false: the request was too long for a link, so the app was opened WITHOUT it */
  prompt_in_link: boolean;
}

export interface AgentRow {
  id: string;
  name: string;
  wired: boolean;
  launchable: boolean;
  /** the desktop APP is installed (Claude Desktop / Codex Desktop) and can be opened with a prompt;
   * independent of `launchable` (a terminal CLI). Absent from older engines = not openable. */
  openable?: boolean;
  cli_path?: string | null;
  config_path?: string | null;
}

export interface DocumentRow {
  doc_id: string;
  source?: string | null;
  byte_size?: number | null;
  demoted?: boolean;
  document_version_id?: string | null;
  asset_id?: string | null;
  chunk_count?: number | null;
  observed_at?: string | null;
  extraction_requested_at?: string | null;
  extraction_requested_agent?: string | null;
  asset_missing?: boolean;
  asset_error?: string;
  kind?: string | null;
  mime?: string | null;
  page_count?: number | null;
  parser?: string | null;
  /** cg378: a transcribed recording that is a document at the moment and may be treated as a call (the engine says so) */
  can_treat_as_call?: boolean;
  findings?: { pending: number; accepted: number; rejected: number; total: number };
  /** `read_in_part` (cg165b): the file was closed as read in part, `{read, of}` sections */
  extraction?: { state: ExtractionState; reason: string | null; read_in_part?: { read: number; of: number } | null };
  /** 2.6: the document's "as of" date (null = undated) and the older badge */
  as_of?: DocDate | null;
  older?: Older | null;
  /** the document's type (cg36); `advisor_analysis` = marked "our analysis" (G1) */
  doc_type?: { type: string; label?: string; basis?: string } | null;
}

export type ExtractionState = "queued" | "running" | "done" | "failed" | "skipped" | "none";

export interface ExtractionDoc {
  /** the local model's per-document pass (Phase 5b) */
  conductor?: { state: ExtractionState | string; reason: string | null; report?: { found?: number; filed?: { proposed?: number }; model_id?: string; elapsed_ms?: number } | null } | null;
  doc_id: string;
  state: ExtractionState;
  requested_at?: string | null;
  started_at?: string | null;
  finished_at?: string | null;
  reason: string | null;
  proposals?: number;
  auto_accepted?: number;
  failed?: number;
}

export interface ExtractionStatus {
  enabled: boolean;
  mode: string;
  idle: boolean;
  pending: number;
  counts: Record<ExtractionState, number>;
  documents: ExtractionDoc[];
}

export interface Changes {
  head: number;
  since: number;
  changed: boolean;
  full_refresh: boolean;
  entity_ids: string[];
  relationships: [string, string, string][];
  doc_ids: string[];
  proposal_ids: string[];
  kinds: Record<string, number>;
}

export interface DocumentsResponse {
  documents: DocumentRow[];
  /** 2.6: counts over the whole register */
  dates?: { dated: number; undated: number; older: number };
  total?: number;
  truncated?: boolean;
  cursor?: string;
}

export interface DocumentText {
  doc_id: string;
  found: boolean;
  source?: string | null;
  links?: { entity_type: string; entity_key: string }[];
  text: string;
  offset: number;
  total_chars: number;
  truncated: boolean;
  next_offset?: number;
  demoted?: boolean;
  error?: string;
  as_of?: DocDate | null;
  older?: Older | null;
}

export interface RemovalPreview {
  doc_id: string;
  will_retract: string[];
  will_keep: string[];
  will_retract_count: number;
  will_keep_count: number;
  caveat?: string;
}

export interface SpotReport {
  ran: boolean;
  reason?: string;
  chunks?: number;
  found?: number;
  proposals?: number;
  auto_accepted?: number;
  failed?: number;
}

export interface IngestResult {
  doc_id?: string;
  /** cg291: read as a document because it looks like an agenda; the person may say it is a call */
  call_refused?: boolean;
  /** read and added, but these parts of the file could not be read */
  warnings?: string[];
  stored?: boolean;
  extracted: boolean;
  unchanged?: boolean;
  /** the same bytes as that other document (kept as its own document under its own name) */
  same_content_as?: string;
  deduped?: boolean;
  parser?: string;
  chunks_indexed?: number;
  byte_size?: number;
  reason?: string;
  install?: boolean;
  extraction_warnings?: string[];
  spotted?: SpotReport;
  /** background extraction (Phase 3a): the ingest returns at once with the job's state */
  extraction?: { status: ExtractionState | string; reason?: string | null };
}

/** cg29 — one file in the ENGINE's import queue (`GET /api/v1/imports`). */
export type EngineImportState = "queued" | "reading" | "searchable" | "extracting" | "done" | "unchanged" | "failed";

/** cg194: how far a container (a zip) is, or how it ended. While reading: done / total / not_added.
 * Finished: the counts by outcome and reason, and the files not opened (the first 200). */
export interface ImportInside {
  done: number;
  total: number;
  not_added: number;
  /** cg200: while read, how many of `done` are NEW documents (not already in the project) */
  added?: number;
  /** cg259: the zip inside this one that is being read now, with its own done of total */
  inner?: { name: string; done: number; total: number };
  imported?: number;
  unchanged?: number;
  by_reason?: Record<string, number>;
  finished?: boolean;
  not_opened?: { name: string; reason: string | null; reason_code?: string | null }[];
}

export interface EngineImportItem {
  id: number;
  path: string;
  name: string | null;
  state: EngineImportState;
  doc_id: string | null;
  reason: string | null;
  reason_code?: string;
  install?: boolean;
  /** cg291: the file looks like an agenda or schedule; "It is a call: import it anyway" is offered */
  call_refused?: boolean;
  /** read and added, but these parts of the file could not be read */
  warnings?: string[];
  /** a failure for a passing reason: the engine will read the file again by itself */
  retrying?: boolean;
  /** the file has the same content as this other document in the project */
  same_content_as?: string;
  chunks?: number;
  extracted?: boolean;
  extraction?: { state: ExtractionState | "off" | string; reason: string | null; proposals?: number | null; auto_accepted?: number | null };
  inside?: ImportInside;
}

export interface ImportSnapshot {
  items: EngineImportItem[];
  counts: Partial<Record<EngineImportState, number>>;
  total: number;
  /** the two stages the tray shows: "searchable N/M" and "extracting N/M" */
  stages: { searchable: { done: number; total: number; failed?: number }; extracted: { done: number; total: number } };
  extraction: { enabled: boolean; paused: boolean; queued: number; running: number; workers?: Record<string, { pid: number }> };
  /** cg223: this project's reading has not started because another project is still importing */
  waiting_for?: { project: string; files: number } | null;
}

export interface Expansion {
  files: string[];
  /** the files above whose data is not on this Mac yet (iCloud / OneDrive / SharePoint placeholders) */
  cloud_only_files?: string[];
  folders_walked: number;
  hidden_skipped: number;
  symlinks_skipped: number;
  unreadable: number;
  hit_file_cap: boolean;
  hit_depth_cap: boolean;
  hit_entry_cap: boolean;
  /** cg147: files found past the file cap (not returned) and files passed over by a `skip` */
  files_over_cap?: number;
  files_skipped_first?: number;
  cancelled: boolean;
  /** 2.3: node_modules/build/… folders and partial/temp/lock files (the watcher's rules) */
  ignored_skipped?: number;
}

/** 2.3 — `cg_pick_folder` / `cg_scan_folders`: each chosen folder, validated and walked. */
export interface FolderPick {
  cancelled: boolean;
  folders: { path: string; display: string; expansion: Expansion }[];
  refused: { path: string; reason: string }[];
}

// ---- graph -----------------------------------------------------------------------------------

export interface ViewNode {
  id: string;
  type: string;
  key?: string | null;
  label: string;
  props?: Record<string, unknown>;
  degree?: number;
  /** 2.1 trust of the fact that put it in the graph */
  trust?: Trust | null;
  /** W1: document links the density cap folded away from this entity */
  more_docs?: number;
}

export interface ViewEdge {
  from: string;
  to: string;
  rel: string;
  /** "weak" (cg26): `from` appears in the subject's documents — `to` is the subject. NOT a fact. */
  kind: "rel" | "mention" | "weak" | "read" | string;
  trust?: Trust | null;
  /** "read": Claude's sentence for how the two documents relate (canongraph/reading.py) */
  statement?: string | null;
  /** weak links only: how many of the subject's documents / passages mention `from` */
  documents?: number;
  passages?: number;
  /** 2.7: the relationship has ENDED — its newest source states it as over. History, not current. */
  ended?: EndedStatus | null;
  /** 2.7: the display date ("Mar 2026") of the edge's newest source document */
  as_of?: string | null;
  /** 2.7: distinct source documents behind the edge (assertions when none is a document) */
  source_count?: number;
  /** W1: a document -> entity mention: how many of the document's passages name the entity */
  weight?: number;
  /** W1: a mention edge's basis — evidence | linked | coref | link */
  source?: string;
}

/** W2: one piece of support for a link, as GET /api/v1/graph/edge returns it */
export interface EdgeSource {
  doc_id: string | null;
  document: string | null;
  quote: string | null;
  quote_kind?: "text" | "file_name" | "passage" | "none" | string;
  /** the words either side of a short quote */
  before?: string;
  after?: string;
  char_start?: number | null;
  char_end?: number | null;
  /** the spreadsheet cell the quote sits in */
  cell?: { sheet: string | null; row: number | null; col: string | null; address: string | null };
  added_by: { kind: "extraction" | "claude" | "curator" | "person" | string; label: string };
  added_at?: string | null;
  trust?: Trust | null;
  reason?: string | null;
  score?: number | null;
  basis?: string;
  origin?: string | null;
}

export interface EdgeInspect {
  kind: string;
  rel: string | null;
  from: { id: string; type: string | null; name: string; doc_id?: string };
  to: { id: string; type: string | null; name: string; doc_id?: string };
  trust?: Trust | null;
  supports: number;
  truncated: boolean;
  sources: EdgeSource[];
  note?: string;
  document_layer?: { type?: string; latest?: boolean; version_rank?: number; version_count?: number };
  conflicts: { open: number; items: { id: string; entity: string; measure: string; verdict: string; class?: string }[] };
}

/** 2.6/2.7: docdates.relations.edge_status — "former" | "until 2023" | "left", as of its source */
export interface EndedStatus {
  text: string;
  until?: string;
  as_of?: string;
}

export interface ViewData {
  /** cg43: absent/"ready" = data; "building" = the engine is preparing the first snapshot (poll); "failed" = it could not */
  status?: "ready" | "building" | "failed";
  building?: { phase?: string; elapsed?: number; retry_after?: number };
  error?: string;
  profile?: string;
  backend?: string;
  graph: {
    nodes: ViewNode[];
    edges: ViewEdge[];
    total_nodes: number;
    shown_nodes: number;
    truncated: boolean;
    matched_nodes?: number;
    offset?: number;
    limit?: number;
    /** whole-memory counts, independent of paging and filters */
    counts?: { by_type: Record<string, number>; nodes: number; edges: number; relationships: number; mentions: number; isolated: number; weak?: number; ended?: number };
    /** W1: the density cap's account — documents left out of the drawing and links folded into `more_docs` */
    clustered?: { documents: number; links: number };
    /** cg26: the confirmed subject — the company this memory is about (absent until confirmed) */
    subject?: { entity_id: string; name: string; confirmed: true } | null;
  };
  types?: Record<string, { color?: string; label?: string }>;
  head?: number;
  recent?: { event_id: number; ts: string; kind: string; summary: string }[];
}

export interface EvidenceRow {
  evidence_id?: string;
  subject?: string;
  chunk_id?: string;
  doc_id: string;
  char_start?: number | null;
  char_end?: number | null;
  proposal_id?: string | null;
  as_of?: DocDateLite | null;
  older?: string | null;
}

export interface EntityNeighbor {
  direction: "in" | "out";
  rel_key: string;
  entity_id: string;
  entity_type?: string | null;
  name: string;
  properties?: Record<string, unknown>;
  demoted?: boolean;
  /** 2.6: the relationship has ENDED ("former", "until 2023") — history, not current */
  ended?: EndedStatus | null;
}

export interface HistoryRow {
  event_id: number;
  ts: string;
  observed_at?: string;
  confidence?: number | null;
  properties: Record<string, unknown>;
  superseded_at?: string | null;
}

/** cg38: one page of one dossier list (`/entity/{id}?section=…`). History is newest first. */
export type EntitySection = "evidence" | "neighbors" | "history" | "provenance" | "documents";
export interface EntitySectionPage<T = unknown> {
  found: boolean;
  section: EntitySection;
  items: T[];
  total: number;
  offset: number;
  /** null on the last page */
  next_offset: number | null;
}

export interface EntityDossier {
  found: boolean;
  error?: string;
  entity_id: string;
  entity_type: string;
  natural_key?: string;
  name: string;
  properties: Record<string, unknown>;
  property_confidence?: Record<string, number | null>;
  low_confidence?: Record<string, boolean>;
  demoted?: boolean;
  neighbors: EntityNeighbor[];
  neighbors_total?: number;
  neighbors_truncated?: boolean;
  documents?: { doc_id: string; source?: string | null; demoted?: boolean; as_of?: DocDateLite | null; older?: string | null }[];
  history?: HistoryRow[];
  history_total?: number;
  /** cg38: the first page of each list; the `*_total` / `*_truncated` say what is left to load */
  history_truncated?: boolean;
  evidence: EvidenceRow[];
  evidence_total?: number;
  evidence_truncated?: boolean;
  /** 2.1 earned autonomy — the entity's trust, per-property trust, and value histories */
  trust?: Trust | null;
  property_trust?: Record<string, PropertyTrust>;
  property_history?: Record<string, PropertyHistoryValue[]>;
  /** 2.1: where a dated history says a DIFFERENT value is current than the one last written
   * (a quote-dated "COO since July" over a later, undated "CFO") — {property: current value} */
  current_by_date?: Record<string, unknown>;
  /** 2.1: dated findings awaiting a person that would make the current value "previous" */
  suggested_history?: Record<string, { value: unknown; time_scope?: TimeScope | null; proposal_id: string; order?: string; known_scope?: TimeScope | null }[]>;
  /** 2.1 open properties: values the extractor found that the schema does not declare */
  undeclared_properties?: string[];
}

export interface NeighborNode {
  entity_id: string;
  name: string;
  entity_type?: string | null;
  hop: number;
  via: { rel_key: string; direction: "in" | "out"; from_entity_id: string; from_name: string };
  demoted?: boolean;
  evidence?: EvidenceRow[];
}

export interface NeighborsResponse {
  found: boolean;
  origin?: { entity_id: string; name: string; entity_type: string };
  hops?: number;
  nodes: NeighborNode[];
  total?: number;
  truncated?: boolean;
}

// ---- review ----------------------------------------------------------------------------------

export type ChangeKind = "entity" | "relationship" | "merge" | "alias" | "extend";

export interface Change {
  kind: ChangeKind | string;
  entity_type?: string;
  entity_key?: string;
  properties?: Record<string, unknown>;
  rel_key?: string;
  from_type?: string;
  from_key?: string;
  to_type?: string;
  to_key?: string;
  winner_key?: string;
  loser_key?: string;
  canonical_key?: string;
  alias_key?: string;
  property?: string;
  /** schema_change proposals */
  op?: string;
  params?: Record<string, unknown>;
  preview?: { impact?: SchemaImpact; warnings?: string[]; changes?: string[] };
  /** how the fact was obtained, e.g. "extracted" | "model_extracted" */
  basis?: string;
}

export interface ProposalEvidence {
  doc_id: string;
  chunk_id?: string;
  char_start?: number;
  char_end?: number;
  /** the cited text itself (Phase 3a) — no document fetch needed */
  quote?: string;
  proposal_id?: string;
}

export interface Reconcile {
  /** 2.1 adds: `history` (dated, ordered values — suggested, never a winner), `corroborate` (a
   * second INDEPENDENT source for an auto value), `repeats` (same source again) */
  verb: "add" | "noop" | "update" | "conflict" | "history" | "corroborate" | "repeats";
  reason?: string;
  conflicts?: Record<string, { known: unknown; incoming: unknown; known_evidence?: ProposalEvidence[]; incoming_evidence?: ProposalEvidence[] }>;
  new_properties?: Record<string, unknown>;
  /** 2.1: the automatic acceptances this finding puts back in front of a person */
  reopens?: string[];
  history?: Record<string, { previous: unknown; current: unknown; known_scope?: TimeScope | null; incoming_scope?: TimeScope | null }>;
}

export interface Salience {
  repetition?: number;
  connected?: boolean;
  valued?: boolean;
  proper?: boolean;
  looks_like_a_quantity?: boolean;
  signals?: number;
  isolated?: boolean;
}

export type ProposalStatus = "pending" | "accepted" | "rejected";

export interface Proposal {
  proposal_id: string;
  origin: string;
  status: ProposalStatus | string;
  change: Change;
  evidence: ProposalEvidence[];
  rationale?: string | null;
  actor?: string | null;
  resolved_by?: string | null;
  resolved_at?: string | null;
  resolution_reason?: string | null;
  auto_accepted?: boolean;
  confidence?: number | null;
  auto_accept_threshold?: number | null;
  reconcile?: Reconcile;
  salience?: Salience;
  /** ranking score (extractor confidence or salience-weighted) */
  score?: number | null;
  basis?: string;
  /** the local model's characterisation of a conflict (Phase 5b) */
  advice?: string | Advice | null;
  model_id?: string | null;
  /** 2.1: why this pending finding is in front of a person — the policy's own words */
  needs_you?: { category: string; reason: string; rank: number } | null;
  /** cg32: why the policy set this finding aside (status `set_aside`) */
  set_aside?: { code: string; reason: string; at?: string | null; by?: string | null } | null;
  /** cg32: an agent reviewed this pending finding and left it for the person, with its reason */
  agent_review?: AgentRecommendation | null;
}

export interface AgentRecommendation {
  decision: "accept" | "reject" | "merge" | "resolve" | "unsure" | string;
  reason: string;
  held?: string | null;
  actor?: string | null;
  ts?: string | null;
  confidence?: number | null;
}








export interface ProposalFacets {
  status: Record<string, number>;
  documents: { doc_id: string; count: number }[];
  kinds: { kind: string; count: number }[];
}

export interface ProposalsResponse {
  proposals: Proposal[];
  count: number;
  total?: number;
  matched?: number;
  scanned?: number;
  scan_truncated?: boolean;
  facets?: ProposalFacets;
  offset?: number;
  next_offset?: number | null;
  salience?: { total: number; isolated: number; connected?: number; valued?: number };
  reconcile?: { conflict?: number; noop?: number; update?: number; add?: number };
  /** cg34: the two queues' counts when a queue was asked for */
  queues?: { enabled: boolean; person: number; doubts: number } | null;
  queue?: "person" | "doubts" | null;
}


export interface ResolveResponse {
  proposal_id?: string;
  status?: string;
  already_resolved?: boolean;
}

// ---- schema ----------------------------------------------------------------------------------

export interface TopologyEntity {
  key: string;
  label?: string;
  properties: string[];
  resolution_keys: string[];
  description?: string;
  count?: number;
  property_types?: Record<string, string>;
  synonyms?: Record<string, string[]>;
  enums?: Record<string, string[]>;
  references?: { property: string; to: string; rel: string }[];
  single_valued?: string[];
  display_property?: string;
  expected?: string[];
  expected_relationships?: string[];
}

export interface TopologyRelation {
  key: string;
  rel_type?: string;
  from: string;
  to: string;
  properties?: string[];
  synonyms?: string[];
  description?: string;
  count?: number;
}

export interface Topology {
  vertical?: string;
  entities: TopologyEntity[];
  relationships: TopologyRelation[];
  metrics?: { name: string; unit?: string }[];
  queries?: { id: string; description?: string; params?: unknown }[];
}

// ---- the living schema (Phase 4) -------------------------------------------------------------

export interface SchemaProperty {
  name: string;
  type: string;
  count: number;
  identity: boolean;
}

export interface SchemaType {
  key: string;
  label: string;
  description: string | null;
  retired: boolean;
  type_id: string;
  resolution_keys: string[];
  count: number;
  properties: SchemaProperty[];
}

export interface SchemaRelation {
  key: string;
  from: string;
  to: string;
  rel_type: string;
  description: string | null;
  properties: string[];
  count: number;
  touches_retired: boolean;
}

export interface SchemaHistoryEntry {
  change_id: number;
  kind: string;
  at: string;
  actor: string;
  reason: string | null;
  undoes: number | null;
  applied: boolean;
  skipped_reason: string | null;
  summary: string;
}

export interface SchemaView {
  vertical: string;
  fingerprint: string;
  head_event_id: number;
  types: SchemaType[];
  relationships: SchemaRelation[];
  retired_types: SchemaType[] | string[];
  history: SchemaHistoryEntry[];
}

export interface SchemaImpact {
  entities: number;
  edges: number;
  properties: number;
  proposals: number;
  proposals_pending: number;
  evidence: number;
  samples: string[];
  relationship_types?: string[];
}

export type SchemaOp =
  | "add_type"
  | "add_property"
  | "add_relationship"
  | "rename_type"
  | "rename_property"
  | "rename_relationship"
  | "retire_type"
  | "restore_type"
  | "retype_property"
  | "retarget_relationship"
  | "describe";

export interface SchemaPreview {
  op: SchemaOp;
  params: Record<string, unknown>;
  dry_run: true;
  changes: string[];
  impact: SchemaImpact;
  warnings: string[];
  preview_fingerprint: string;
}

export interface SchemaApplyResult {
  applied: boolean;
  op: string;
  params: Record<string, unknown>;
  change_ids: number[];
  impact: SchemaImpact;
  warnings: string[];
  fingerprint: string;
  undoes?: number;
}

export interface MigrateStatus {
  state: "idle" | "running" | "done" | "failed";
  target?: string;
  done?: number;
  total?: number | null;
  started_at?: number;
  finished_at?: number | null;
  error?: string | null;
  profile?: string;
  to?: string;
}

// ---- shell -----------------------------------------------------------------------------------

export interface EngineStatus {
  status: "starting" | "running" | "stopped" | string;
  detail?: string;
  log?: string[];
}

export interface LaunchRefusal {
  reason: string;
  message: string;
}

// ---- CanonGraph 2.1 — Autopilot (earned autonomy, packs, tables) ----------------------------------

/** How an accepted fact got into the graph. `confirmed` = a person; `agent` = an agent's explicit
 * write; `auto` = the policy (corroborated or an earned type); `tentative` = written at once, usable,
 * always labelled, upgraded or removed later. */
export type Trust = "confirmed" | "agent" | "auto" | "tentative";

export interface TimeScope {
  valid_from?: string;
  as_of?: string;
  text?: string;
}

export interface PropertyTrust {
  trust: Trust | null;
  independent_sources?: number;
  time_scope?: TimeScope | null;
  contested?: boolean;
  reopened?: boolean;
  reopened_by?: string[];
  /** 2.6: newest source date of the CURRENT value, and every source's date */
  as_of?: DocDateLite | null;
  sources_as_of?: { doc_id: string; source?: string | null; display: string }[];
}

export interface PropertyHistoryValue {
  value: unknown;
  current: boolean;
  trust: Trust | null;
  time_scope: TimeScope | null;
  doc_ids: string[];
  as_of?: DocDateLite | null;
  current_by?: "quote_date" | "graph" | "newer_source" | string;
}

export type ActivityKind = "extract" | "sweep" | "review" | "agent" | "spotcheck" | "policy" | "undo"
  | "set_aside" | "restore" | "known" | "agent_review" | "agent_audit";

export interface ActivityEntry {
  group_id: string;
  kind: ActivityKind | string;
  title: string;
  counts: Record<string, number | string | null>;
  at: string | null;
  first_event_id: number;
  last_event_id: number | null;
  event_ids: number[];
  undo: { available: boolean; event_ids: number[]; proposal_ids: string[] };
  /** cg32: "agent reviewed" on an agent run's entry */
  badge?: string;
  actor?: string | null;
  /** cg80: an automatic-merge entry's merges, each undoable on its own */
  merges?: ActivityMerge[];
}

export interface ActivityMerge {
  event_id: number;
  entity_type: string | null;
  loser: string | null;
  winner: string | null;
  kind?: string | null;
  reason?: string | null;
}

export interface ActivityFeed {
  entries: ActivityEntry[];
  head: number;
  count: number;
}

export interface ActivityUndoResult {
  group_id: string;
  undone: number;
  proposal_ids: string[];
  reason?: string;
  merge_event_id?: number;
}

export type AutonomyMode = "off" | "earning" | "on";

export interface AutonomyStratum {
  kind: "entity" | "relationship";
  type: string;
  /** a type's table-read findings are measured apart from its prose ones */
  extractor?: string | null;
  mode: AutonomyMode;
  override: "review" | "trust" | null;
  effective: AutonomyMode;
  right: number;
  wrong: number;
  unsure: number;
  n: number;
  precision: number | null;
  lower: number;
  effective_n?: number;
  pooled_right?: number;
  pooled_wrong?: number;
  pooled_memories?: number;
  findings: { pending: number; tentative: number; auto: number; agent: number; confirmed: number; rejected: number };
  spotcheck_eligible: number;
  answers_to_promotion: number;
}





export type PackStatus = "active" | "disabled" | "partial" | "inactive";

export interface PackRow {
  pack: string;
  label: string;
  summary: string;
  status: PackStatus;
  types: string[];
}

export interface PacksResponse {
  packs: PackRow[];
  auto_activated: string[];
  budget: number;
}

export interface AutoSchemaEntry {
  change_id: number;
  kind: "type_added" | "pack_enable" | "pack_disable" | "property_promoted" | string;
  summary: string;
  reason: string;
  at: string | null;
  applied?: boolean;
  undoable: boolean;
  /** cg80: the kinds a move onto the universal core stopped tagging (kind "core_moved") */
  quieted?: string[];
}

export interface AutoSchemaActivity {
  activity: AutoSchemaEntry[];
  auto_types: { type: string; change_id: number; at: string | null; reason: string | null }[];
  budget: number;
}

export interface PackPlanRow {
  status: PackStatus;
  detected: boolean;
  signal_docs: string[];
  signal_sources: number;
  grounding?: { ok: boolean; grounded_types: string[]; types: Record<string, { spans: number; documents: number; examples: string[] }> };
  decision: string;
}

export interface AutoSchemaPlan {
  /** cg31: the engine is working the plan out in the background (it reads the documents with the
   * extraction model); ask again later */
  pending?: boolean;
  /** cg31: the plan is from an earlier state of the memory; a fresh one is being made */
  stale?: boolean;
  candidates: { key?: string; type?: string; label?: string; examples?: string[] }[];
  budget: { limit: number; used: number; left: number };
  packs?: { plan?: { packs: Record<string, PackPlanRow> } };
  property_proposals?: { type: string; property: string; entities: number; documents: number }[];
  /** GET only: per suggested pack/type, the grounding a person reads */
  why?: { kind: "pack" | "type"; name: string; reason?: string; mined_spans?: number; mined_documents?: number; examples?: string[]; grounding?: unknown }[];
}

export interface TableColumn {
  label: string;
  name: string;
  type: string;
  unit: string | null;
}

export interface TableInfo {
  sql_name: string;
  table_id: string;
  doc_id: string;
  document_version_id?: string;
  source: string;
  title: string;
  sheet: string | null;
  page: number | null;
  header_row?: number;
  columns: TableColumn[];
  row_count: number;
  truncated: boolean;
  preview?: unknown[][];
  /** CG 3.0: where the table sits in its sheet ("A3:M52"), the title lines above it, whether its
   * sheet is hidden, and how many of its rows are the sheet's own totals / section labels */
  range?: string;
  caption?: string | null;
  hidden?: boolean;
  totals?: number;
  sections?: number;
}

/** CG 3.0: one sheet of a workbook, as the reader found it (GET /api/v1/tables/sheets). */
export interface SheetInfo {
  name: string;
  state: "visible" | "hidden" | "veryHidden" | string;
  kind?: string;
  rows: number;
  max_row?: number;
  max_col?: number;
  tables: number;
  error?: string;
  clipped_rows?: number;
  clipped_cols?: number;
  error_cells?: number;
}

export interface CellCitation {
  table: string;
  /** absent on the search route's compact citations (it carries `cell` instead) */
  row?: number;
  column: string;
  doc_id: string;
  document_version_id?: string;
  sheet: string | null;
  page: number | null;
  src_row: number;
  src_col: string;
  char_start: number | null;
  char_end: number | null;
  raw: string;
  cell: string;
}

export interface TableRow {
  values: unknown[];
  citations: CellCitation[];
  cited_cells?: number;
  /** CG 3.0: the sheet cell ranges the row was read or computed from ("COST SAVINGS!E6:E11") */
  cells?: string[];
  cells_more?: number;
}

export interface TableQueryResult {
  sql: string;
  columns: string[];
  rows: TableRow[];
  tables?: string[];
  lineage?: unknown;
  truncated?: boolean;
  /** CG 3.0: the documents / sheets / ranges the result read, and a warning over a truncated table */
  sources?: { table: string; title: string | null; doc_id: string; source: string | null; sheet: string | null; page: number | null; range?: string | null; truncated?: boolean }[];
  warning?: string;
}

/** A numeric/aggregate question a table answered — SQLite computed every number. */
export interface TableResult {
  question: string;
  answer: string | null;
  sql: string;
  table: string | null;
  title: string | null;
  columns: string[];
  rows: TableRow[];
  lineage?: unknown;
  basis: "deterministic" | "model_sql" | string;
}

// ---- gaps + contradictions (2.1 REST reads over the MCP verbs) -------------------------------------

export interface GapNorm {
  kind: "property" | "relationship" | string;
  attribute: string;
  direction: string | null;
  peers_with: number;
  peers_total: number;
  rate: number;
  source: "declared" | "inferred" | string;
  evidence: string;
}

export interface GapRow {
  entity_type: string;
  key: string;
  name: string | null;
  entity_id: string;
  degree: number;
  filled_properties: number;
  missing: GapNorm[];
}

export interface GapsResponse {
  gaps: GapRow[];
  gaps_total: number;
  gaps_returned: number;
  capped: boolean;
  notes?: string[];
}

export interface ContradictionRow {
  entity_type: string;
  natural_key: string;
  name: string | null;
  property: string;
  values: { value: unknown; time_scope?: TimeScope | null; sources?: unknown[] }[];
  source_count: number;
  gap_days: number;
  reason: string;
  history?: boolean;
  history_note?: string;
}

export interface ContradictionsResponse {
  contradictions: ContradictionRow[];
  contradiction_count: number;
  total: number;
  truncated: boolean;
}

// ---- context pack (POST /v1/context_pack) ------------------------------------------------------------

export interface ContextPackFact {
  id: string;
  name: string;
  type: string;
  trust: Trust | null;
  properties: { key: string; value: unknown; trust: Trust | null; time_scope: TimeScope | null; contested: boolean }[];
  related: unknown[];
  sources: number[];
}

export interface ContextPackSource {
  n: number;
  doc_id: string;
  document: string;
  page: number | null;
  heading: string | null;
  text: string;
  truncated: boolean;
  mentions: Mention[];
}

export interface ContextPack {
  topic: string;
  memory: string;
  generated_at: string;
  answer: unknown;
  answer_reason?: string | null;
  table: unknown;
  facts: ContextPackFact[];
  sources: ContextPackSource[];
  budget_tokens: number;
  cut: string[];
  tokens: number;
}

export interface ContextPackResponse {
  format: "markdown" | "json";
  pack: ContextPack;
  markdown?: string;
}

// ---- one-click client wiring (GET/POST /v1/clients/connect) -----------------------------------------

export type ClientId = "claude_code" | "claude_desktop" | "codex" | "cursor";

export interface ConnectRow {
  client: ClientId;
  wired: boolean;
  command: string | null;
  profile: string | null;
  config_path: string;
  command_ok: boolean;
  /** connected = current form; stale = an entry exists but is out of date (see `reason`) */
  state?: "connected" | "stale" | "not_connected" | "unknown";
  reason?: "pinned_project" | "old_command" | "missing_command" | "hand_edited" | "unrecognised" | "unreadable" | null;
  via_plugin?: boolean;
  /** false = calls are not being recorded here, so nothing is said about use */
  use_known?: boolean;
  /** epoch seconds of its last call in the open project, or null */
  last_used?: number | null;
  /** claude_code only: the app-installed integration (skills + hooks + server). */
  integration?: { installed: boolean; up_to_date: boolean; plugin_conflict: boolean };
}

/** GET/POST /api/v1/integrations/claude-code — the preview, and what an apply did. */
export interface IntegrationPlan {
  action: "install" | "uninstall";
  changes: { path: string; change: "create" | "update" | "unchanged" | "remove"; what: string }[];
  installed: boolean;
  plugin_conflict: boolean;
  done?: boolean;
}

export interface ConnectStatus {
  command: string | null;
  command_found: boolean;
  /** "app": the app's own launcher (the default); "cli": a developer's installed CLI. */
  command_kind?: "app" | "cli" | null;
  install: string;
  clients: ConnectRow[];
}

export interface ConnectResult {
  client: ClientId;
  memory: string;
  written: boolean;
  via_plugin?: boolean;
  note?: string;
  config_path?: string;
  command?: string;
  args?: string[];
  backup?: string | null;
  restart?: string | null;
}

/** GET /api/v1/facts/impact — what acting on one entity touches (CG 2.3). */
export interface FactImpact {
  entity_id: string;
  entity_type: string;
  name: string;
  key: unknown;
  relationships: number;
  documents: number;
  demoted: boolean;
  verified: boolean;
  /** why a retract would be refused (a merge winner / alias target), or null */
  retract_refused: string | null;
}

/** CG 2.3 — POST /api/v1/profiles/export and /api/v1/export/graph */
export interface ExportResult {
  path: string;
  bytes: number;
  format?: "json" | "markdown";
  counts?: { entities?: number; relationships?: number; documents?: number };
  manifest?: { counts?: { entities?: number; relationships?: number; documents?: number } };
}

/** GET /api/v1/profiles/import/inspect */
export interface ArchiveInfo {
  path: string;
  memory: string | null;
  created_at: string | null;
  canongraph_version: string | null;
  schema_version: number | null;
  counts: { entities?: number | null; relationships?: number | null; documents?: number | null; events?: number | null };
  bytes: number;
  importable: boolean;
  problem: string | null;
  reason?: string;
  suggested_name: string;
}

/** POST /api/v1/profiles/import */
export interface ImportResult {
  imported: string;
  from: string | null;
  rebuilt: boolean;
  note: string | null;
  counts: { entities?: number | null; relationships?: number | null; documents?: number | null };
}

/** POST /api/v1/diagnostics */
export interface DiagnosticsBundle {
  text: string;
  redactions: number;
  generated_at: string;
  sections: Record<string, unknown>;
}

/** cg_update_check — what the updater found on the release feed. */
export interface UpdateStatus {
  current: string;
  available: boolean;
  version: string | null;
  notes: string | null;
  date: string | null;
  feed: string;
}

/** CG 2.4 — POST/GET /api/v1/graph/rebuild (canongraph/regraph.py). */
export interface RebuildGraph {
  rebuild_id?: number;
  status: "never" | "running" | "done" | "superseded";
  documents?: number;
  pending?: number;
  started_at?: string | null;
  finished_at?: string | null;
  report?: {
    set_aside_entities?: number;
    set_aside_relationships?: number;
    refound?: number;
    group_id?: string;
  } | null;
}

// ---- cg26: the memory's subject (canongraph/subject_rest.py) ----------------------------------
// The company a folder of documents is about. The engine infers it; a person confirms it once, with
// its other names. After that the engine adds WEAK links (isolated node → subject: "appears in
// <subject>'s documents") — context, never facts.

/** "computing": the engine is still reading the documents for its first answer — ask again */
export type SubjectState = "none" | "inferred" | "confirmed" | "computing";
export type SubjectFormKind = "descriptor" | "acronym" | "title_only" | "added";

export interface SubjectCandidate {
  form: string;
  kind: SubjectFormKind;
  /** pre-tick it */
  suggested: boolean;
  /** already confirmed */
  confirmed?: boolean;
  why: string;
  documents?: number;
  entity_id?: string;
  entity_type?: string;
}

export interface SubjectAlternative {
  entity_id: string;
  name: string;
  score: number;
  titled_documents: number;
  mentioned_documents: number;
}

export interface SubjectView {
  state: SubjectState;
  /** when state is "none" because there is nothing to read yet */
  reason?: string;
  subject?: { entity_id: string; name: string };
  /** the confirmed other names (empty unless confirmed) */
  forms: string[];
  candidates: SubjectCandidate[];
  alternatives: SubjectAlternative[];
  weak_links: number;
  documents: number;
  confirmed_by?: string;
  confirmed_at?: string;
  /** cg76: a confirmation (or its undo) is recorded and the graph is still catching up to it */
  applying?: boolean;
  /** cg76: the candidates/alternatives are from a moment ago (an import is moving the log) */
  stale?: boolean;
}

export interface SubjectUndoResult {
  undone: boolean;
  subject?: string;
  reason?: string;
}

// ---- cg27 — the memory's fiscal-year start (canongraph/docdates/fiscal.py) -----------------------

/** `GET /api/v1/settings/fiscal-year`. `start_month` is 1..12 (1 = the calendar year); `basis` says
 * where it came from: a person ("user"), a document that states it ("inferred"), or nothing
 * ("default"). `inferred` is shown even when a person's setting overrides it. */
/** Graph 2.0 K1 — Settings → Projects → Source authority */
export interface SourceAuthoritySetting {
  order: string[];
  ranked: { key: string; label: string }[];
  classes: { key: string; label: string }[];
  material_gap: number;
  basis: "default" | "user";
  kind: "data_room" | "deal_flow";
  defaults?: Record<string, string[]>;
  set_by?: string | null;
  set_at?: string | null;
}

export interface FiscalYearSetting {
  start_month: number;
  basis: "default" | "user" | "inferred";
  inferred?: { start_month: number; doc_id: string; document: string; evidence: string | null };
  /** when documents disagree: every stated start, most-stated first */
  candidates?: { start_month: number; documents: number; doc_ids: string[] }[];
  set_by?: string | null;
  set_at?: string | null;
}

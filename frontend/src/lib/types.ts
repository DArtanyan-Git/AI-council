export type Theme = "dark" | "light";
export type Lang = "ru" | "en";
export type DiscussionProfile = "economy" | "balance" | "deep";
export type FeedView = "columns" | "feed";
export type VerdictKind = "agree" | "partial" | "disagree" | "propose";

export interface Stance {
  verdict: VerdictKind;
  summary: string;
  points: string[];
  risks: string[];
  open_questions: string[];
  parsed_from_xml?: boolean;
}

export interface Seat {
  id: string;
  name: string;
  mention_handle: string;
  avatar_id: string;
  color: string;
  provider_id: string;
  transport: "cli" | "mcp" | "http";
  app: string;
  model: string;
  debate_model?: string;
  effort: string;
  is_executor: boolean;
  enabled: boolean;
  paused_reason: string;
  integrations: string[] | null;
}

export interface DiscussionBoard {
  goal?: string;
  agreed?: string[];
  disagreements?: string[];
  minority_risks?: string[];
  open_questions?: string[];
  rounds_covered?: number;
}

export type RoomKind = "council" | "work" | "chat" | "assistant";

export interface Room {
  id: string;
  title: string;
  room_kind?: RoomKind;
  busy?: boolean;
  project_dir: string;
  pinned_files: string[];
  discussion_mode: string;
  discussion_profile: DiscussionProfile;
  seats: Seat[];
  same_model_groups: string[][];
  input_mode: "council" | "live";
  max_handoffs: number;
  summary_digest: string;
  summary_board: DiscussionBoard;
  access_mode: "readonly" | "full";
  yolo_mode: boolean;
  extra_dirs: string[];
  web_search_enabled: boolean;
  integrations: string[];
  budget_spent_usd: number;
  budget_limit_usd: number | null;
  summary_seat_id: string;
  current_round: number;
  round_status: "idle" | "collecting" | "waiting_gate" | "consensus_reached" | "interrupted";
  message_count?: number;
  created_at: string;
  updated_at: string;
}

export interface ToolUse {
  name: string;
  status: string;
  detail: string;
  ok: boolean;
  url?: string;
  running?: boolean; // only while the answer is being written
}

export interface UsageInfo {
  input_tokens: number;
  cache_read_tokens: number;
  cache_write_tokens: number;
  output_tokens: number;
  cost_usd: number | null;
  is_estimated: boolean;
  billing: "subscription" | "api_payg" | "free" | "local";
}

export interface ChangedFile {
  path: string;
  status: "A" | "M" | "D";
  added: number | null;
  removed: number | null;
}

export interface Message {
  id: number;
  room_id: string;
  client_request_id?: string | null;
  sender: string;
  sender_label: string;
  sender_type: "user" | "system" | "seat";
  via: string;
  content: string;
  stance?: Stance | null;
  phase?: string;
  round_num: number;
  is_error: boolean;
  is_pass?: boolean;
  meta: {
    is_pass?: boolean;
    pass_note?: string;
    stance?: Stance;
    is_spec?: boolean;
    images?: { name: string; path: string; url: string }[];
    duration_ms?: number;
    usage?: UsageInfo | null;
    tools?: ToolUse[];
    sources?: { url: string; title: string }[];
    memory_citations?: { source_room_id: string; source_message_id: number | null; snippet: string }[];
    changes?: { project_dir: string; before: string; after: string; files: ChangedFile[]; snapshot_id?: number; error?: string } | null;
    plan?: string[];
    model?: string;
    effort?: string;
    needs_auth?: boolean;
    quota_exceeded?: boolean;
    handoff_from?: string;
    rolled_over?: boolean;
  };
  created_at: string;
}

export interface ApprovalCard {
  id: string;
  room_id: string;
  seat_id: string;
  folder: string;
  command: string;
  reason: string;
  send?: { connection: string; tool: string; about: string; files: string[] } | null;
}

export interface TaskCard {
  id: string;
  room_id: string;
  project_dir: string;
  file_path: string;
  title: string;
  goal?: string;
  status: "draft" | "approved" | "running" | "reviewing" | "done" | "error";
  status_label: string;
  executor_seat_id: string;
  reviewer_seat_id?: string;
  review_mode?: "peer" | "self" | "none";
  launch_path: string;
  iteration: number;
  max_iterations: number;
  budget_limit_usd: number | null;
  budget_spent_usd: number;
  error: string;
  content?: string;
  created_at: string;
  updated_at: string;
}

export interface RoundSnapshot {
  id: number;
  room_id: string;
  round_num: number;
  project_dir: string;
  pre_commit: string;
  post_commit: string;
  changed_files: ChangedFile[];
  seat_id: string;
  message_id: number | null;
  rolled_back_at: string | null;
  created_at: string;
}

export interface LiveSeatState {
  status: "idle" | "reading" | "thinking" | "speaking" | "done" | "pass" | "quota" | "handoff";
  tool: "" | "file" | "web" | "code" | "peers";
  detail: string;
  verdict: "" | VerdictKind;
  progress: number;
  placed: boolean;
  streamText: string;
  tools: ToolUse[];
}

export interface UiPrefs {
  theme: Theme;
  lang: Lang;
  wizard_done: boolean;
  hall_compact: boolean;
  feed_view: FeedView;
}

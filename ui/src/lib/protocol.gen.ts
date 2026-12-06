// Üretildi: tools/gen_protocol.py (kaynak: daemon/src/masa_daemon/protocol.py). Elle düzenleme.

export const PROTOCOL_VERSION = 1;

export const ERROR_CODES = ["bad_request", "unauthorized", "version_mismatch", "not_found", "forbidden_profile", "forbidden_cwd", "limit_reached", "internal", "forbidden_path", "busy", "locked", "approval_required", "corrupt", "confirm_required"] as const;
export type ErrorCode = (typeof ERROR_CODES)[number];

export const AGENT_STATES = ["starting", "running", "tool", "permission", "your_turn", "error", "ended", "interrupted", "unknown"] as const;
export type AgentState = (typeof AGENT_STATES)[number];

export const AGENT_EVENT_KINDS = ["session.start", "session.end", "prompt", "tool.start", "tool.end", "tool.error", "permission.request", "waiting.user", "turn.end", "turn.error", "subagent.start", "subagent.end", "compact"] as const;
export type AgentEventKind = (typeof AGENT_EVENT_KINDS)[number];

export const PROVIDERS = ["claude", "antigravity", "codex"] as const;
export type Provider = (typeof PROVIDERS)[number];

export const EVENT_SOURCES = ["hook", "process", "session_file"] as const;
export type EventSource = (typeof EVENT_SOURCES)[number];

export const CONFIDENCES = ["certain", "external"] as const;
export type Confidence = (typeof CONFIDENCES)[number];

export const ATTENTION_STATES = ["permission", "your_turn", "error"] as const;
export type AttentionState = (typeof ATTENTION_STATES)[number];

export const NOTE_STATUSES = ["acik", "isleniyor", "bitti", "arsiv"] as const;
export type NoteStatus = (typeof NOTE_STATUSES)[number];

export const NOTE_KINDS = ["link", "metin"] as const;
export type NoteKind = (typeof NOTE_KINDS)[number];

export const NOTE_SOURCES = ["masa", "cli", "telegram"] as const;
export type NoteSource = (typeof NOTE_SOURCES)[number];

export const NOTE_MEDIA_KINDS = ["image", "video"] as const;
export type NoteMediaKind = (typeof NOTE_MEDIA_KINDS)[number];

export interface AccountAddApiRequest {
  v: 1;
  id: string;
  cmd: "account.add_api";
  data: ApiAddParams;
}

export interface AccountAddParams {
  tool: "claude" | "agy" | "codex";
  label?: string | null;
}

export interface AccountAddRequest {
  v: 1;
  id: string;
  cmd: "account.add";
  data: AccountAddParams;
}

export interface AccountAddResult {
  account_id: string;
  accounts: AccountSummary[];
  login_profile: string;
  warnings?: string[];
}

export interface AccountIdParams {
  id: string;
}

export interface AccountList {
  accounts: AccountSummary[];
  switch?: AccountSwitch | null;
}

export interface AccountListRequest {
  v: 1;
  id: string;
  cmd: "account.list";
  data: Empty;
}

export interface AccountRemoveRequest {
  v: 1;
  id: string;
  cmd: "account.remove";
  data: AccountIdParams;
}

export interface AccountRenameParams {
  id: string;
  label: string;
}

export interface AccountRenameRequest {
  v: 1;
  id: string;
  cmd: "account.rename";
  data: AccountRenameParams;
}

export interface AccountSetDefaultRequest {
  v: 1;
  id: string;
  cmd: "account.set_default";
  data: AccountIdParams;
}

export interface AccountSetSwitchRequest {
  v: 1;
  id: string;
  cmd: "account.set_switch";
  data: AccountSwitch;
}

export interface AccountSummary {
  id: string;
  label: string;
  tool: "claude" | "agy" | "codex" | "api";
  order?: number;
  uses_home_config?: boolean;
  launch_default?: boolean;
  logged_in?: boolean | null;
  email?: string | null;
  usage?: AccountUsage | null;
  api?: ApiInfo | null;
}

export interface AccountSwitch {
  auto?: boolean;
  threshold_pct?: number;
  caps?: Record<string, number>;
}

export interface AccountUsage {
  five_hour_pct?: number | null;
  weekly_pct?: number | null;
  five_hour_resets_at?: number | null;
  weekly_resets_at?: number | null;
  measured_at?: number | null;
  stale?: boolean;
  five_hour_certainty?: "official" | "measured" | "estimated" | null;
  weekly_certainty?: "official" | "measured" | "estimated" | null;
}

export interface AccountsChangedEvent {
  v: 1;
  seq: number;
  event: "accounts.changed";
  data: AccountList;
}

export interface ActivityAppendedEvent {
  v: 1;
  seq: number;
  event: "activity.appended";
  data: ActivityItem;
}

export interface ActivityItem {
  id: string;
  ts: number;
  project_id?: string | null;
  terminal_id?: string | null;
  session_id?: string | null;
  kind: "session.start" | "session.end" | "prompt" | "tool.start" | "tool.end" | "tool.error" | "permission.request" | "waiting.user" | "turn.end" | "turn.error" | "subagent.start" | "subagent.end" | "compact";
  state_after?: "starting" | "running" | "tool" | "permission" | "your_turn" | "error" | "ended" | "interrupted" | "unknown" | null;
  detail: Record<string, string | number | boolean | null>;
}

export interface ActivityList {
  items: ActivityItem[];
}

export interface ActivityListParams {
  project_id?: string | null;
  before?: number | null;
  limit: number;
}

export interface ActivityListRequest {
  v: 1;
  id: string;
  cmd: "activity.list";
  data: ActivityListParams;
}

export interface Agent {
  session_id: string;
  provider: "claude" | "antigravity" | "codex";
  state: "starting" | "running" | "tool" | "permission" | "your_turn" | "error" | "ended" | "interrupted" | "unknown";
  attention: boolean;
  confidence: "certain" | "external";
  project_id?: string | null;
  terminal_id?: string | null;
  desktop?: boolean;
  subagents: number;
  error_reason?: string | null;
  context_pct?: number | null;
  context_approx?: boolean;
  started_at: number;
  updated_at: number;
}

export interface AgentEvent {
  ts: number;
  provider: "claude" | "antigravity" | "codex";
  kind: "session.start" | "session.end" | "prompt" | "tool.start" | "tool.end" | "tool.error" | "permission.request" | "waiting.user" | "turn.end" | "turn.error" | "subagent.start" | "subagent.end" | "compact";
  source: "hook" | "process" | "session_file";
  confidence: "certain" | "external";
  session_id: string;
  project_id?: string | null;
  terminal_id?: string | null;
  launch_id?: string | null;
  detail: Record<string, string | number | boolean | null>;
}

export interface AgentUpdatedEvent {
  v: 1;
  seq: number;
  event: "agent.updated";
  data: Agent;
}

export interface AgyQuota {
  status: "limit_reached" | "reset_passed" | "no_error_seen" | "no_source";
  last_error_at?: number | null;
  resets_at?: number | null;
  last_activity_at?: number | null;
  checked_at: number;
  reason: string;
}

export interface ApiAckPaidRequest {
  v: 1;
  id: string;
  cmd: "api.ack_paid";
  data: AccountIdParams;
}

export interface ApiAddParams {
  provider: "openai" | "anthropic" | "gemini" | "openrouter" | "groq" | "mistral" | "deepseek" | "custom";
  label?: string | null;
  api_key: string;
  base_url?: string | null;
  budget_usd?: number | null;
}

export interface ApiAddResult {
  account_id: string;
  accounts: AccountSummary[];
  warnings?: string[];
}

export interface ApiBudgetParams {
  id: string;
  budget_usd?: number | null;
  auto_pause?: boolean | null;
}

export interface ApiInfo {
  provider: "openai" | "anthropic" | "gemini" | "openrouter" | "groq" | "mistral" | "deepseek" | "custom";
  base_url: string | null;
  key_present: boolean;
  key_hint: string | null;
  budget_usd: number | null;
  month_cost_usd: number;
  month_calls: number;
  month_input_tokens: number;
  month_output_tokens: number;
  unpriced_calls: number;
  budget_state: "none" | "ok" | "warn" | "over";
  budget_pct: number | null;
  paused: boolean;
  auto_pause: boolean;
  paid_ack: boolean;
  calls_total: number;
  last_ok_at: number | null;
  last_error_at: number | null;
  last_error: string | null;
}

export interface ApiPausedParams {
  id: string;
  paused: boolean;
}

export interface ApiRecordUsageRequest {
  v: 1;
  id: string;
  cmd: "api.record_usage";
  data: ApiUsageParams;
}

export interface ApiSetBudgetRequest {
  v: 1;
  id: string;
  cmd: "api.set_budget";
  data: ApiBudgetParams;
}

export interface ApiSetPausedRequest {
  v: 1;
  id: string;
  cmd: "api.set_paused";
  data: ApiPausedParams;
}

export interface ApiTestRequest {
  v: 1;
  id: string;
  cmd: "api.test";
  data: AccountIdParams;
}

export interface ApiTestResult {
  ok: boolean;
  message: string;
  latency_ms: number;
  accounts: AccountSummary[];
}

export interface ApiUsageParams {
  id: string;
  model: string;
  input_tokens: number;
  output_tokens: number;
}

export interface ApiUsageResult {
  cost_usd?: number | null;
  budget_state: "none" | "ok" | "warn" | "over";
  accounts: AccountSummary[];
}

export interface AttachFrame {
  type: "attach";
  token: string;
  cols: number;
  rows: number;
}

export interface AttentionChanged {
  items: AttentionItem[];
}

export interface AttentionChangedEvent {
  v: 1;
  seq: number;
  event: "attention.changed";
  data: AttentionChanged;
}

export interface AttentionItem {
  session_id: string;
  state: "permission" | "your_turn" | "error";
  since: number;
  project_id?: string | null;
  terminal_id?: string | null;
}

export interface BriefMarketItem {
  key: string;
  label: string;
  value: number;
  change_pct: number;
  as_of: string;
  stale: boolean;
}

export interface BriefNewsItem {
  title: string;
  source: string;
  url: string;
  published_at: string;
}

export interface BrowserAgentExecParams {
  action: "tabs" | "navigate" | "snapshot" | "click" | "type" | "scroll" | "wait" | "screenshot";
  page_id?: string | null;
  url?: string;
  new_tab?: boolean;
  ref?: string | null;
  text?: string;
  delta_y?: number;
  wait_ms?: number;
}

export interface BrowserAgentExecRequest {
  v: 1;
  id: string;
  cmd: "browser.agent.exec";
  data: BrowserAgentExecParams;
}

export interface BrowserAgentExecResult {
  ok: boolean;
  page_id?: string | null;
  url?: string;
  host?: string;
  title?: string;
  snapshot?: string;
  image_b64?: string;
  tabs?: BrowserOpenTab[];
  message?: string;
}

export interface BrowserAgentPrompt {
  request_id: string;
  action: "tabs" | "navigate" | "snapshot" | "click" | "type" | "scroll" | "wait" | "screenshot";
  page_id?: string | null;
  url?: string;
  new_tab?: boolean;
  ref?: string | null;
  text?: string;
  delta_y?: number;
  wait_ms?: number;
}

export interface BrowserAgentReplyParams {
  request_id: string;
  ok: boolean;
  page_id?: string | null;
  url?: string;
  title?: string;
  snapshot?: string;
  image_b64?: string;
  message?: string;
}

export interface BrowserAgentReplyRequest {
  v: 1;
  id: string;
  cmd: "browser.agent.reply";
  data: BrowserAgentReplyParams;
}

export interface BrowserAgentRequestEvent {
  v: 1;
  seq: number;
  event: "browser.agent.request";
  data: BrowserAgentPrompt;
}

export interface BrowserAgentStopParams {
  reason?: string;
}

export interface BrowserAgentStopRequest {
  v: 1;
  id: string;
  cmd: "browser.agent.stop";
  data: BrowserAgentStopParams;
}

export interface BrowserExclusions {
  defaults: string[];
  custom: string[];
}

export interface BrowserExclusionsGetRequest {
  v: 1;
  id: string;
  cmd: "browser.exclusions.get";
  data: Empty;
}

export interface BrowserExclusionsSetParams {
  custom: string[];
}

export interface BrowserExclusionsSetRequest {
  v: 1;
  id: string;
  cmd: "browser.exclusions.set";
  data: BrowserExclusionsSetParams;
}

export interface BrowserOpenTab {
  page_id: string;
  url?: string;
  title?: string;
  active?: boolean;
  has_password_field?: boolean;
}

export interface BrowserPageShareParams {
  page_id: string;
  shared: boolean;
  url?: string;
  title?: string;
  text?: string;
  incognito?: boolean;
  has_password_field?: boolean;
}

export interface BrowserPageShareRequest {
  v: 1;
  id: string;
  cmd: "browser.page.share";
  data: BrowserPageShareParams;
}

export interface BrowserPageSharedRequest {
  v: 1;
  id: string;
  cmd: "browser.page.shared";
  data: Empty;
}

export interface BrowserSharedList {
  pages: BrowserSharedPage[];
}

export interface BrowserSharedPage {
  page_id: string;
  url: string;
  host: string;
  title: string;
  shared_at: number;
  expires_at: number;
  text: string;
}

export interface BrowserTabsSyncParams {
  tabs: BrowserOpenTab[];
}

export interface BrowserTabsSyncRequest {
  v: 1;
  id: string;
  cmd: "browser.tabs.sync";
  data: BrowserTabsSyncParams;
}

export interface BrowserVisit {
  id: number;
  url: string;
  host: string;
  title: string;
  visited_at: number;
  duration_ms: number;
}

export interface BrowserVisitClearParams {
  visit_id?: number | null;
  host?: string | null;
  all?: boolean;
}

export interface BrowserVisitClearRequest {
  v: 1;
  id: string;
  cmd: "browser.visit.clear";
  data: BrowserVisitClearParams;
}

export interface BrowserVisitHit {
  visit: BrowserVisit;
  snippet: HistorySnip[];
}

export interface BrowserVisitList {
  visits: BrowserVisit[];
}

export interface BrowserVisitRecentParams {
  limit?: number;
  host?: string | null;
}

export interface BrowserVisitRecentRequest {
  v: 1;
  id: string;
  cmd: "browser.visit.recent";
  data: BrowserVisitRecentParams;
}

export interface BrowserVisitRecordParams {
  visit_id?: number | null;
  url: string;
  title?: string;
  visited_at?: number | null;
  duration_ms?: number;
  incognito?: boolean;
  page_id?: string | null;
  redirect_chain?: string[];
}

export interface BrowserVisitRecordRequest {
  v: 1;
  id: string;
  cmd: "browser.visit.record";
  data: BrowserVisitRecordParams;
}

export interface BrowserVisitRecordResult {
  recorded: boolean;
  visit?: BrowserVisit | null;
  reason?: "ok" | "incognito" | "excluded" | "auth_path" | "invalid_url" | "rate_limited" | "path_policy";
}

export interface BrowserVisitSearchParams {
  query: string;
  host?: string | null;
  since?: number | null;
  until?: number | null;
  limit?: number;
}

export interface BrowserVisitSearchRequest {
  v: 1;
  id: string;
  cmd: "browser.visit.search";
  data: BrowserVisitSearchParams;
}

export interface BrowserVisitSearchResult {
  hits: BrowserVisitHit[];
}

export interface ComponentChangedEvent {
  v: 1;
  seq: number;
  event: "component.changed";
  data: ComponentInfo;
}

export interface ComponentEmergencyStopRequest {
  v: 1;
  id: string;
  cmd: "component.emergency_stop";
  data: Empty;
}

export interface ComponentInfo {
  name: string;
  label?: string;
  enabled: boolean;
  status: "disabled" | "stopped" | "starting" | "running" | "crashed" | "failed";
  mcp?: boolean;
  port?: number | null;
  pid?: number | null;
  restarts?: number;
  started_at?: number | null;
  next_retry_at?: number | null;
  last_error?: string;
}

export interface ComponentList {
  components: ComponentInfo[];
}

export interface ComponentListRequest {
  v: 1;
  id: string;
  cmd: "component.list";
  data: Empty;
}

export interface ComponentNameParams {
  name: string;
}

export interface ComponentRestartRequest {
  v: 1;
  id: string;
  cmd: "component.restart";
  data: ComponentNameParams;
}

export interface ComponentStartRequest {
  v: 1;
  id: string;
  cmd: "component.start";
  data: ComponentNameParams;
}

export interface ComponentStopRequest {
  v: 1;
  id: string;
  cmd: "component.stop";
  data: ComponentNameParams;
}

export interface DaemonShutdownParams {
  kill_terminals: boolean;
}

export interface DaemonShutdownRequest {
  v: 1;
  id: string;
  cmd: "daemon.shutdown";
  data: DaemonShutdownParams;
}

export interface DailyBrief {
  generated_at: string;
  expires_at: string;
  stale?: boolean;
  news: BriefNewsItem[];
  markets: BriefMarketItem[];
}

export interface DataPanel {
  name: string;
  title: string;
  privacy: string;
  interval_s: number;
  stale_after_s: number;
  stale?: boolean;
  generated_at?: number | null;
  last_error?: string | null;
  last_error_at?: number | null;
  problem?: string | null;
  data?: JsonValue;
}

export interface DataPanelGetParams {
  name: string;
}

export interface DataPanelList {
  panels: DataPanel[];
}

export type Empty = Record<string, never>;

export interface ErrorFrame {
  type: "error";
  code: "bad_request" | "unauthorized" | "version_mismatch" | "not_found" | "forbidden_profile" | "forbidden_cwd" | "limit_reached" | "internal" | "forbidden_path" | "busy" | "locked" | "approval_required" | "corrupt" | "confirm_required";
  message: string;
}

export interface ErrorInfo {
  code: "bad_request" | "unauthorized" | "version_mismatch" | "not_found" | "forbidden_profile" | "forbidden_cwd" | "limit_reached" | "internal" | "forbidden_path" | "busy" | "locked" | "approval_required" | "corrupt" | "confirm_required";
  message: string;
}

export interface ErrorResponse {
  v: 1;
  id: string;
  ok: false;
  error: ErrorInfo;
}

export interface ExitFrame {
  type: "exit";
  exit_code?: number | null;
}

export interface GitStatus {
  branch?: string | null;
  detached: boolean;
  ahead: number;
  behind: number;
  changed: number;
  worktrees: Worktree[];
}

export interface Handoff {
  active_goal?: string | null;
  last_step?: string | null;
  next_step?: string | null;
  open_question?: string | null;
  raw?: string | null;
}

export interface Health {
  ok: boolean;
  protocol_version: number;
  daemon_version: string;
  pid: number;
}

export interface HelloParams {
  token: string;
  protocol_version: number;
}

export interface HelloRequest {
  v: number;
  id: string;
  cmd: "hello";
  data: HelloParams;
}

export interface HelloResult {
  protocol_version: number;
  daemon_version: string;
}

export interface HistoryContinueParams {
  id: string;
}

export interface HistoryContinueRequest {
  v: 1;
  id: string;
  cmd: "history.continue";
  data: HistoryContinueParams;
}

export interface HistoryHit {
  session_id: string;
  seq: number;
  ts?: number | null;
  title?: string | null;
  project?: string | null;
  account?: string | null;
  provider: string;
  snippet: HistorySnip[];
}

export interface HistorySearchParams {
  query: string;
  project?: string | null;
  provider?: string | null;
  since?: number | null;
  until?: number | null;
  offset?: number;
  limit?: number;
}

export interface HistorySearchRequest {
  v: 1;
  id: string;
  cmd: "history.search";
  data: HistorySearchParams;
}

export interface HistorySearchResult {
  hits: HistoryHit[];
  more: boolean;
  indexing: boolean;
}

export interface HistorySessionDetail {
  session: HistorySessionSummary;
  turns: HistoryTurn[];
}

export interface HistorySessionList {
  sessions: HistorySessionSummary[];
  more: boolean;
  indexing: boolean;
}

export interface HistorySessionParams {
  id: string;
}

export interface HistorySessionRequest {
  v: 1;
  id: string;
  cmd: "history.session";
  data: HistorySessionParams;
}

export interface HistorySessionSummary {
  id: string;
  provider: string;
  account?: string | null;
  project?: string | null;
  title?: string | null;
  turns: number;
  last_ctx_tokens?: number | null;
  started?: number | null;
  ended?: number | null;
}

export interface HistorySessionsParams {
  project?: string | null;
  offset?: number;
  limit?: number;
}

export interface HistorySessionsRequest {
  v: 1;
  id: string;
  cmd: "history.sessions";
  data: HistorySessionsParams;
}

export interface HistorySnip {
  text: string;
  hit: boolean;
}

export interface HistoryTurn {
  seq: number;
  ts?: number | null;
  prompt: string;
  tools: string[];
  files: string[];
  reply_head: string;
}

export interface IcerialCommitParams {
  source_id: "google_takeout" | "apple_privacy" | "whatsapp" | "bookmarks" | "youtube" | "meta" | "x_twitter" | "microsoft" | "spotify" | "telegram" | "discord" | "netflix" | "linkedin";
  file_path: string;
  lang?: "tr" | "en" | null;
  raw_data_dir?: string | null;
  selected_sender?: string | null;
  selected_chat?: string | null;
  include_messages?: boolean;
  write_to_vault?: boolean;
  confirm_vault_write?: boolean;
}

export interface IcerialCommitRequest {
  v: 1;
  id: string;
  cmd: "icerial.commit";
  data: IcerialCommitParams;
}

export interface IcerialCommitResult {
  source_id: "google_takeout" | "apple_privacy" | "whatsapp" | "bookmarks" | "youtube" | "meta" | "x_twitter" | "microsoft" | "spotify" | "telegram" | "discord" | "netflix" | "linkedin";
  content_sha256: string;
  raw_archive_path: string;
  manifest_path: string;
  raw_copied: boolean;
  vault_note_rel?: string | null;
  vault_written: boolean;
  duplicate?: boolean;
  sensitivity: "E3" | "E4";
  message: string;
}

export interface IcerialGuideSource {
  id: "google_takeout" | "apple_privacy" | "whatsapp" | "bookmarks" | "youtube" | "meta" | "x_twitter" | "microsoft" | "spotify" | "telegram" | "discord" | "netflix" | "linkedin";
  name: string;
  official_url: string;
  secondary_urls?: string[];
  expected_duration: string;
  formats: string[];
  file_structure: string;
  best_data: string;
  difficulty: "kolay" | "orta" | "zor";
  steps: string[];
  privacy_note: string;
  has_parser: boolean;
  default_sensitivity: "E3" | "E4";
  default_target_dir: "03-kaynaklar" | "ozel";
}

export interface IcerialOptionItem {
  id: string;
  label: string;
  count: number;
}

export interface IcerialPreviewParams {
  source_id: "google_takeout" | "apple_privacy" | "whatsapp" | "bookmarks" | "youtube" | "meta" | "x_twitter" | "microsoft" | "spotify" | "telegram" | "discord" | "netflix" | "linkedin";
  file_path: string;
  lang?: "tr" | "en" | null;
  raw_data_dir?: string | null;
  selected_sender?: string | null;
  selected_chat?: string | null;
  include_messages?: boolean;
}

export interface IcerialPreviewRequest {
  v: 1;
  id: string;
  cmd: "icerial.preview";
  data: IcerialPreviewParams;
}

export interface IcerialPreviewResult {
  source_id: "google_takeout" | "apple_privacy" | "whatsapp" | "bookmarks" | "youtube" | "meta" | "x_twitter" | "microsoft" | "spotify" | "telegram" | "discord" | "netflix" | "linkedin";
  lang: "tr" | "en";
  file_name: string;
  file_size_bytes: number;
  content_sha256: string;
  has_parser: boolean;
  sensitivity: "E3" | "E4";
  allow_external_ai?: boolean;
  target_vault_rel: string;
  raw_data_dir: string;
  vault_ready: boolean;
  vault_mode?: "yeni_iskelet" | "taninan_vault" | "taninmayan_dolu" | null;
  already_imported?: boolean;
  item_count?: number;
  stats?: Record<string, number>;
  warnings?: string[];
  available_senders?: IcerialOptionItem[];
  available_chats?: IcerialOptionItem[];
  markdown_preview?: string;
}

export interface IcerialSourcesParams {
  lang?: "tr" | "en" | null;
}

export interface IcerialSourcesRequest {
  v: 1;
  id: string;
  cmd: "icerial.sources";
  data: IcerialSourcesParams;
}

export interface IcerialSourcesResult {
  lang: "tr" | "en";
  sources: IcerialGuideSource[];
  raw_data_dir: string;
  vault_ready: boolean;
  vault_mode?: "yeni_iskelet" | "taninan_vault" | "taninmayan_dolu" | null;
}

export interface Idea {
  id: number;
  key?: string;
  title: string;
  note: string;
  status: "demleniyor" | "plana_alindi" | "birakildi";
  source: "masa" | "ajan" | "ice_aktarim" | "vault_inbox" | "vault_not";
  file?: string;
  category?: string;
  readonly?: boolean;
  sources?: ("masa" | "ajan" | "ice_aktarim" | "vault_inbox" | "vault_not")[];
  created_at: number;
  updated_at: number;
}

export interface IdeaAddParams {
  title: string;
  note?: string;
  status?: "demleniyor" | "plana_alindi" | "birakildi";
}

export interface IdeaAddRequest {
  v: 1;
  id: string;
  cmd: "idea.add";
  data: IdeaAddParams;
}

export interface IdeaCandidate {
  origin: string;
  title: string;
  note: string;
  file: string;
  category?: string;
}

export interface IdeaCandidateList {
  candidates: IdeaCandidate[];
}

export interface IdeaCandidatesRequest {
  v: 1;
  id: string;
  cmd: "idea.candidates";
  data: Empty;
}

export interface IdeaDeleteParams {
  id: number;
}

export interface IdeaDeleteRequest {
  v: 1;
  id: string;
  cmd: "idea.delete";
  data: IdeaDeleteParams;
}

export interface IdeaImportItem {
  origin: string;
  title: string;
  note?: string;
}

export interface IdeaImportParams {
  items: IdeaImportItem[];
}

export interface IdeaImportRequest {
  v: 1;
  id: string;
  cmd: "idea.import";
  data: IdeaImportParams;
}

export interface IdeaList {
  ideas: Idea[];
}

export interface IdeaListParams {
  status?: "demleniyor" | "plana_alindi" | "birakildi" | null;
  source?: "masa" | "ajan" | "ice_aktarim" | "vault_inbox" | "vault_not" | null;
  query?: string | null;
}

export interface IdeaListRequest {
  v: 1;
  id: string;
  cmd: "idea.list";
  data: IdeaListParams;
}

export interface IdeaUpdateParams {
  id: number;
  title?: string | null;
  note?: string | null;
  status?: "demleniyor" | "plana_alindi" | "birakildi" | null;
}

export interface IdeaUpdateRequest {
  v: 1;
  id: string;
  cmd: "idea.update";
  data: IdeaUpdateParams;
}

export interface IdeasChangedEvent {
  v: 1;
  seq: number;
  event: "ideas.changed";
  data: IdeaList;
}

export interface InboxAppendParams {
  text: string;
}

export interface InboxAppendRequest {
  v: 1;
  id: string;
  cmd: "inbox.append";
  data: InboxAppendParams;
}

export type JsonValue = unknown;

export interface KasaApproval {
  site: string;
  approved_at: number;
}

export interface KasaApproveRequest {
  v: 1;
  id: string;
  cmd: "kasa.approve";
  data: KasaSiteParams;
}

export interface KasaChangePasswordParams {
  old_password: string;
  new_password: string;
}

export interface KasaChangePasswordRequest {
  v: 1;
  id: string;
  cmd: "kasa.change_password";
  data: KasaChangePasswordParams;
}

export interface KasaChangedEvent {
  v: 1;
  seq: number;
  event: "kasa.changed";
  data: KasaStatus;
}

export interface KasaCopyParams {
  id: string;
  field?: "password" | "username";
  grant?: string | null;
}

export interface KasaCopyRequest {
  v: 1;
  id: string;
  cmd: "kasa.copy";
  data: KasaCopyParams;
}

export interface KasaCopyResult {
  field: "password" | "username";
  site: string;
  clear_after_s: number;
}

export interface KasaDeleteRequest {
  v: 1;
  id: string;
  cmd: "kasa.delete";
  data: KasaEntryIdParams;
}

export interface KasaEntry {
  id: string;
  name: string;
  host: string;
  username: string;
  folder?: string;
  site: string;
  approved: boolean;
  has_totp?: boolean;
  has_notes?: boolean;
  url_count?: number;
  custom_field_count?: number;
  source?: string;
  updated_at?: number;
}

export interface KasaEntryIdParams {
  id: string;
  grant?: string | null;
}

export interface KasaEntryList {
  entries: KasaEntry[];
  total: number;
  approvals: KasaApproval[];
}

export interface KasaFillCandidate {
  id: string;
  name: string;
  username: string;
  host: string;
  site: string;
  exact_host: boolean;
}

export interface KasaFillCandidatesParams {
  url: string;
}

export interface KasaFillCandidatesRequest {
  v: 1;
  id: string;
  cmd: "kasa.fill.candidates";
  data: KasaFillCandidatesParams;
}

export interface KasaFillCandidatesResult {
  locked: boolean;
  https: boolean;
  has_entry?: boolean;
  registrable_host?: string | null;
  candidates: KasaFillCandidate[];
}

export interface KasaFillPrompt {
  request_id: string;
  page_id: string;
  entry_id: string;
  entry_name: string;
  username: string;
  entry_host: string;
  site: string;
  page_host: string;
}

export interface KasaFillRequestParams {
  page_id?: string | null;
  query?: string;
}

export interface KasaFillRequestRequest {
  v: 1;
  id: string;
  cmd: "kasa.fill.request";
  data: KasaFillRequestParams;
}

export interface KasaFillRequestResult {
  status: "pending_user_confirm" | "locked" | "no_match" | "no_https_page";
  page_id?: string | null;
  site?: string | null;
  entry_name?: string | null;
}

export interface KasaFillRequestedEvent {
  v: 1;
  seq: number;
  event: "kasa.fill.requested";
  data: KasaFillPrompt;
}

export interface KasaForgetDeviceRequest {
  v: 1;
  id: string;
  cmd: "kasa.forget_device";
  data: Empty;
}

export interface KasaGrantParams {
  grant?: string | null;
}

export interface KasaImportDeleteSourceRequest {
  v: 1;
  id: string;
  cmd: "kasa.import.delete_source";
  data: KasaPathParams;
}

export interface KasaImportParams {
  path: string;
  format?: "auto" | "bitwarden_json" | "bitwarden_encrypted_json" | "bitwarden_csv" | "1password_1pux" | "1password_csv" | "chrome_csv";
  export_password?: string | null;
  grant?: string | null;
}

export interface KasaImportRequest {
  v: 1;
  id: string;
  cmd: "kasa.import";
  data: KasaImportParams;
}

export interface KasaImportResult {
  added: number;
  duplicates: number;
  skipped_non_login: number;
  skipped_invalid: number;
  total: number;
  can_delete_source: boolean;
  detected_format?: string;
  secure_delete_hint?: string;
}

export interface KasaListParams {
  query?: string;
  limit?: number;
  grant?: string | null;
}

export interface KasaListRequest {
  v: 1;
  id: string;
  cmd: "kasa.list";
  data: KasaListParams;
}

export interface KasaLockRequest {
  v: 1;
  id: string;
  cmd: "kasa.lock";
  data: Empty;
}

export interface KasaLookupParams {
  host: string;
}

export interface KasaLookupRequest {
  v: 1;
  id: string;
  cmd: "kasa.lookup";
  data: KasaLookupParams;
}

export interface KasaLookupResult {
  locked: boolean;
  exists: boolean | null;
  names: string[];
}

export interface KasaPathParams {
  path: string;
}

export interface KasaRevokeRequest {
  v: 1;
  id: string;
  cmd: "kasa.revoke";
  data: KasaSiteParams;
}

export interface KasaSettingsParams {
  idle_minutes?: number | null;
  clipboard_seconds?: number | null;
  grant?: string | null;
}

export interface KasaSettingsRequest {
  v: 1;
  id: string;
  cmd: "kasa.settings";
  data: KasaSettingsParams;
}

export interface KasaSetupParams {
  password: string;
  idle_minutes?: number;
  grant?: string | null;
}

export interface KasaSetupRequest {
  v: 1;
  id: string;
  cmd: "kasa.setup";
  data: KasaSetupParams;
}

export interface KasaSiteParams {
  site: string;
  grant?: string | null;
}

export interface KasaStatus {
  exists: boolean;
  unlocked: boolean;
  entry_count?: number | null;
  remembered?: boolean;
  idle_minutes?: number;
  clipboard_seconds?: number;
  locks_at?: number | null;
  retry_after_ms?: number;
  recovered?: boolean;
  rollback?: boolean;
  source_pending?: boolean;
}

export interface KasaStatusRequest {
  v: 1;
  id: string;
  cmd: "kasa.status";
  data: Empty;
}

export interface KasaUnlockParams {
  password: string;
  remember?: boolean;
}

export interface KasaUnlockRememberedRequest {
  v: 1;
  id: string;
  cmd: "kasa.unlock_remembered";
  data: KasaGrantParams;
}

export interface KasaUnlockRequest {
  v: 1;
  id: string;
  cmd: "kasa.unlock";
  data: KasaUnlockParams;
}

export interface LaunchTemplate {
  id: string;
  label: string;
  profile: string;
  where: "project" | "chief";
  prompt?: string;
  builtin?: boolean;
}

export interface Limit {
  five_hour_pct?: number | null;
  weekly_pct?: number | null;
  measured_at?: number | null;
  stale: boolean;
  certainty?: "official" | "measured" | "estimated";
}

export interface LimitUpdatedEvent {
  v: 1;
  seq: number;
  event: "limit.updated";
  data: Limit;
}

export interface Note {
  id: number;
  text: string;
  kind: "link" | "metin";
  status: "acik" | "isleniyor" | "bitti" | "arsiv";
  source: "masa" | "cli" | "telegram";
  project?: string | null;
  agent_note?: string | null;
  created_at: number;
  updated_at: number;
  media?: NoteMedia[];
}

export interface NoteAddParams {
  text?: string;
  project?: string | null;
  source?: "masa" | "cli" | "telegram";
  media?: NoteMediaRef[];
}

export interface NoteAddRequest {
  v: 1;
  id: string;
  cmd: "note.add";
  data: NoteAddParams;
}

export interface NoteChangedEvent {
  v: 1;
  seq: number;
  event: "note.changed";
  data: Note;
}

export interface NoteDeleteParams {
  id: number;
}

export interface NoteDeleteRequest {
  v: 1;
  id: string;
  cmd: "note.delete";
  data: NoteDeleteParams;
}

export interface NoteDeleted {
  id: number;
}

export interface NoteDeletedEvent {
  v: 1;
  seq: number;
  event: "note.deleted";
  data: NoteDeleted;
}

export interface NoteList {
  notes: Note[];
}

export interface NoteListParams {
  status?: "acik" | "isleniyor" | "bitti" | "arsiv" | null;
}

export interface NoteListRequest {
  v: 1;
  id: string;
  cmd: "note.list";
  data: NoteListParams;
}

export interface NoteMedia {
  id: number;
  sha256: string;
  mime: string;
  kind: "image" | "video";
  size_bytes: number;
  original_name: string;
  created_at: number;
  position?: number;
  url?: string | null;
  url_expires_at?: number | null;
}

export interface NoteMediaAttachParams {
  note_id: number;
  sha256: string;
  original_name: string;
}

export interface NoteMediaAttachRequest {
  v: 1;
  id: string;
  cmd: "note.media_attach";
  data: NoteMediaAttachParams;
}

export interface NoteMediaDetachParams {
  note_id: number;
  sha256: string;
}

export interface NoteMediaDetachRequest {
  v: 1;
  id: string;
  cmd: "note.media_detach";
  data: NoteMediaDetachParams;
}

export interface NoteMediaRef {
  sha256: string;
  original_name: string;
}

export interface NoteMediaSignParams {
  sha256: string;
}

export interface NoteMediaSignRequest {
  v: 1;
  id: string;
  cmd: "note.media_sign";
  data: NoteMediaSignParams;
}

export interface NoteMediaSigned {
  sha256: string;
  url: string;
  expires_at: number;
}

export interface NoteUpdateParams {
  id: number;
  status?: "acik" | "isleniyor" | "bitti" | "arsiv" | null;
  agent_note?: string | null;
  project?: string | null;
}

export interface NoteUpdateRequest {
  v: 1;
  id: string;
  cmd: "note.update";
  data: NoteUpdateParams;
}

export interface OkResponse {
  v: 1;
  id: string;
  ok: true;
  data: Record<string, JsonValue>;
}

export interface PanelGetRequest {
  v: 1;
  id: string;
  cmd: "panel.get";
  data: DataPanelGetParams;
}

export interface PanelListRequest {
  v: 1;
  id: string;
  cmd: "panel.list";
  data: Empty;
}

export interface PanelUpdatedEvent {
  v: 1;
  seq: number;
  event: "panel.updated";
  data: DataPanel;
}

export interface PoolStatus {
  source: "file" | "url" | "none";
  reachable?: boolean | null;
  last_ok_at?: number | null;
  last_error_at?: number | null;
  requests?: number;
  reason: string;
}

export interface ProfileSummary {
  name: string;
  label: string;
  available?: boolean;
  first_prompt?: boolean;
}

export interface Project {
  id: string;
  name: string;
  status?: string | null;
  phase?: string | null;
  next_action?: string | null;
  folder?: string | null;
  updated?: string | null;
  workers: WorkerLine[];
  description?: string | null;
  card_path?: string | null;
}

export interface ProjectDetail {
  project: Project;
  handoff?: Handoff | null;
  decisions: string[];
  git?: GitStatus | null;
}

export interface ProjectGetParams {
  project_id: string;
}

export interface ProjectGetRequest {
  v: 1;
  id: string;
  cmd: "project.get";
  data: ProjectGetParams;
}

export interface ProjectSuggestion {
  id: string;
  name: string;
  code_path: string;
  rel_code_path: string;
  has_git?: boolean;
  default_branch?: string | null;
  already_in_vault?: boolean;
  selected?: boolean;
}

export interface ProjectUpdatedEvent {
  v: 1;
  seq: number;
  event: "project.updated";
  data: ProjectDetail;
}

export interface ProjectsChanged {
  projects: Project[];
}

export interface ProjectsChangedEvent {
  v: 1;
  seq: number;
  event: "projects.changed";
  data: ProjectsChanged;
}

export interface QuotaPool {
  label?: string | null;
  pct: number;
  measured_at?: number | null;
  certainty?: "official" | "measured" | "estimated";
}

export interface QuotaState {
  antigravity_last_error_at?: number | null;
  pool?: QuotaPool | null;
  pool_configured?: boolean;
  antigravity?: AgyQuota | null;
  pool_status?: PoolStatus | null;
}

export interface QuotaUpdatedEvent {
  v: 1;
  seq: number;
  event: "quota.updated";
  data: QuotaState;
}

export interface ResizeFrame {
  type: "resize";
  cols: number;
  rows: number;
}

export interface RestoreChanged {
  offer?: RestoreOffer | null;
}

export interface RestoreChangedEvent {
  v: 1;
  seq: number;
  event: "restore.changed";
  data: RestoreChanged;
}

export interface RestoreDismissRequest {
  v: 1;
  id: string;
  cmd: "restore.dismiss";
  data: Empty;
}

export interface RestoreFailure {
  key: string;
  reason: string;
}

export interface RestoreItem {
  key: string;
  profile: string;
  project_id?: string | null;
  worktree_id?: string | null;
  account_id?: string | null;
  account_label?: string | null;
  title: string;
  cwd: string;
  resume?: boolean;
  hidden?: boolean;
  problem?: string | null;
  note?: string | null;
}

export interface RestoreOffer {
  saved_at: number;
  clean: boolean;
  items: RestoreItem[];
}

export interface RestoreOpened {
  key: string;
  terminal: Terminal;
  note?: string | null;
}

export interface RestoreResult {
  opened: RestoreOpened[];
  failed: RestoreFailure[];
  layout?: JsonValue;
}

export interface RestoreRunRequest {
  v: 1;
  id: string;
  cmd: "restore.run";
  data: Empty;
}

export interface ResyncFrame {
  type: "resync";
}

export interface SettingsGetRequest {
  v: 1;
  id: string;
  cmd: "settings.get";
  data: Empty;
}

export interface SettingsSetParams {
  key: string;
  value: JsonValue;
}

export interface SettingsSetRequest {
  v: 1;
  id: string;
  cmd: "settings.set";
  data: SettingsSetParams;
}

export interface SettingsValues {
  values: Record<string, JsonValue>;
}

export interface SetupCancelRequest {
  v: 1;
  id: string;
  cmd: "setup.cancel";
  data: Empty;
}

export interface SetupConfigStatus {
  vault_root: string;
  vault_ok: boolean;
  code_root: string;
  code_ok: boolean;
  accounts: number;
  local_file: boolean;
  restart_needed?: boolean;
}

export interface SetupConfigureParams {
  vault_root: string;
  code_root?: string | null;
}

export interface SetupConfigureRequest {
  v: 1;
  id: string;
  cmd: "setup.configure";
  data: SetupConfigureParams;
}

export interface SetupInspectVaultParams {
  path: string;
}

export interface SetupInspectVaultRequest {
  v: 1;
  id: string;
  cmd: "setup.inspect_vault";
  data: SetupInspectVaultParams;
}

export interface SetupInstallParams {
  target: "claude" | "agy" | "obsidian";
}

export interface SetupInstallRequest {
  v: 1;
  id: string;
  cmd: "setup.install";
  data: SetupInstallParams;
}

export interface SetupProgress {
  target: "claude" | "agy" | "obsidian";
  phase: "hazirlaniyor" | "kuruluyor" | "dogrulaniyor" | "bitti" | "hata" | "atlandi-ag" | "iptal";
  message?: string | null;
}

export interface SetupProgressEvent {
  v: 1;
  seq: number;
  event: "setup.progress";
  data: SetupProgress;
}

export interface SetupScanCodeParams {
  code_root: string;
  vault_root?: string | null;
}

export interface SetupScanCodeProjectsRequest {
  v: 1;
  id: string;
  cmd: "setup.scan_code_projects";
  data: SetupScanCodeParams;
}

export interface SetupScanCodeResult {
  projects: ProjectSuggestion[];
}

export interface SetupStatus {
  tools: SetupToolStatus[];
  config?: SetupConfigStatus | null;
  busy?: "claude" | "agy" | "obsidian" | null;
  last?: SetupProgress[];
}

export interface SetupStatusRequest {
  v: 1;
  id: string;
  cmd: "setup.status";
  data: Empty;
}

export interface SetupToolStatus {
  target: "claude" | "agy";
  state: "yok" | "kurulu" | "eski" | "dogrulanamadi";
  version?: string | null;
  path?: string | null;
  note?: string | null;
  manual_url: string;
}

export interface SetupWizardStatusRequest {
  v: 1;
  id: string;
  cmd: "setup.wizard_status";
  data: Empty;
}

export interface SetupWizardSubmitParams {
  lang?: string;
  user_name?: string;
  vault_root: string;
  use_subfolder?: boolean;
  code_root?: string | null;
  projects?: ProjectSuggestion[];
  selected_tools?: string[];
  skill_profile?: "minimal" | "yazilim" | "web" | "oyun";
  link_instructions?: boolean;
  agent_isolation?: boolean;
  tanisma_aktar?: boolean;
}

export interface SetupWizardSubmitRequest {
  v: 1;
  id: string;
  cmd: "setup.wizard_submit";
  data: SetupWizardSubmitParams;
}

export interface Snapshot {
  projects: Project[];
  terminals: Terminal[];
  agents: Agent[];
  tasks: Task[];
  limit?: Limit | null;
  attention: AttentionItem[];
  settings: Record<string, JsonValue>;
  daily_brief?: DailyBrief | null;
  vault_root?: string;
  code_root?: string;
  profiles?: ProfileSummary[];
  accounts?: AccountSummary[];
  account_switch?: AccountSwitch | null;
  safe_mode?: boolean;
  notes?: Note[];
  restore?: RestoreOffer | null;
  panels?: DataPanel[];
  quota?: QuotaState | null;
  components?: ComponentInfo[];
}

export interface SnapshotRequest {
  v: 1;
  id: string;
  cmd: "snapshot";
  data: Empty;
}

export interface TanismaCategory {
  id: string;
  title: string;
  description: string;
  hassas_e4?: boolean;
}

export interface TanismaDismissParams {
  reason?: string | null;
}

export interface TanismaDismissRequest {
  v: 1;
  id: string;
  cmd: "tanisma.dismiss";
  data: TanismaDismissParams;
}

export interface TanismaDismissResult {
  state: TanismaState;
}

export interface TanismaFinishParams {
  lang?: "tr" | "en" | null;
  mode?: "hizli" | "tam" | null;
  answers?: Record<string, string> | null;
  skipped?: string[] | null;
}

export interface TanismaFinishRequest {
  v: 1;
  id: string;
  cmd: "tanisma.finish";
  data: TanismaFinishParams;
}

export interface TanismaFinishResult {
  state: TanismaState;
  profile_written?: boolean;
  private_written?: boolean;
  profile_protected?: boolean;
  profile_preview?: string;
  message?: string;
}

export interface TanismaGetParams {
  lang?: "tr" | "en" | null;
}

export interface TanismaGetRequest {
  v: 1;
  id: string;
  cmd: "tanisma.get";
  data: TanismaGetParams;
}

export interface TanismaGetResult {
  state: TanismaState;
  categories: TanismaCategory[];
  questions: TanismaQuestion[];
  profile_preview?: string;
}

export interface TanismaQuestion {
  id: string;
  kategori: string;
  tip: "text" | "textarea" | "single" | "multi";
  hizli?: boolean;
  hassas_e4?: boolean;
  soru: string;
  ipucu?: string;
  secenekler?: string[];
}

export interface TanismaSaveDraftParams {
  lang?: "tr" | "en" | null;
  mode?: "hizli" | "tam" | null;
  current_index?: number | null;
  answers?: Record<string, string> | null;
  skipped?: string[] | null;
}

export interface TanismaSaveDraftRequest {
  v: 1;
  id: string;
  cmd: "tanisma.save_draft";
  data: TanismaSaveDraftParams;
}

export interface TanismaSaveDraftResult {
  state: TanismaState;
  profile_preview?: string;
}

export interface TanismaState {
  status?: "baslamadi" | "devam_ediyor" | "tamamlandi" | "reddedildi";
  lang?: "tr" | "en";
  mode?: "hizli" | "tam";
  current_index?: number;
  answers?: Record<string, string>;
  skipped?: string[];
  answered_count?: number;
  total_count?: number;
  quick_count?: number;
  vault_ready?: boolean;
  vault_synced?: boolean;
  profile_rel_path?: string;
  private_rel_path?: string;
  profile_protected?: boolean;
  updated_at?: string | null;
  completed_at?: string | null;
  dismissed_at?: string | null;
  e4_uyari?: boolean;
}

export interface Task {
  id: string;
  project: string;
  title: string;
  path?: string | null;
  model?: string | null;
  status: string;
  started?: string | null;
  details?: string[];
  editable?: boolean;
}

export interface TasksChanged {
  tasks: Task[];
}

export interface TasksChangedEvent {
  v: 1;
  seq: number;
  event: "tasks.changed";
  data: TasksChanged;
}

export interface TemplateDeleteParams {
  id: string;
}

export interface TemplateDeleteRequest {
  v: 1;
  id: string;
  cmd: "template.delete";
  data: TemplateDeleteParams;
}

export interface TemplateLaunchParams {
  template_id: string;
  project_id?: string | null;
  account_id?: string | null;
}

export interface TemplateLaunchRequest {
  v: 1;
  id: string;
  cmd: "template.launch";
  data: TemplateLaunchParams;
}

export interface TemplateList {
  items: LaunchTemplate[];
}

export interface TemplateListRequest {
  v: 1;
  id: string;
  cmd: "template.list";
  data: Empty;
}

export interface TemplateSaveParams {
  id?: string | null;
  label: string;
  profile: string;
  where: "project" | "chief";
  prompt?: string;
}

export interface TemplateSaveRequest {
  v: 1;
  id: string;
  cmd: "template.save";
  data: TemplateSaveParams;
}

export interface Terminal {
  id: string;
  launch_id: string;
  project_id?: string | null;
  profile: string;
  account_id?: string | null;
  account_label?: string | null;
  worktree_id?: string | null;
  limit_reached?: boolean;
  seal?: "waiting" | "sent" | "done" | "timeout" | null;
  hidden?: boolean;
  title: string;
  title_full?: string | null;
  has_active_process?: boolean;
  cwd: string;
  status: "running" | "exited";
  exit_code?: number | null;
  started_at: number;
  last_activity_at: number;
}

export interface TerminalCloseParams {
  id: string;
  force: boolean;
}

export interface TerminalCloseRequest {
  v: 1;
  id: string;
  cmd: "terminal.close";
  data: TerminalCloseParams;
}

export interface TerminalContinueParams {
  id: string;
  account_id?: string | null;
}

export interface TerminalContinueRequest {
  v: 1;
  id: string;
  cmd: "terminal.continue";
  data: TerminalContinueParams;
}

export interface TerminalExited {
  id: string;
  exit_code?: number | null;
}

export interface TerminalExitedEvent {
  v: 1;
  seq: number;
  event: "terminal.exited";
  data: TerminalExited;
}

export interface TerminalFocusParams {
  id: string;
}

export interface TerminalFocusRequest {
  v: 1;
  id: string;
  cmd: "terminal.focus";
  data: TerminalFocusParams;
}

export interface TerminalHiddenParams {
  id: string;
  hidden: boolean;
}

export interface TerminalOpenParams {
  project_id?: string | null;
  profile: string;
  worktree_id?: string | null;
  account_id?: string | null;
  hidden?: boolean | null;
}

export interface TerminalOpenRequest {
  v: 1;
  id: string;
  cmd: "terminal.open";
  data: TerminalOpenParams;
}

export interface TerminalOpenedEvent {
  v: 1;
  seq: number;
  event: "terminal.opened";
  data: Terminal;
}

export interface TerminalRenameParams {
  id: string;
  title: string;
}

export interface TerminalRenameRequest {
  v: 1;
  id: string;
  cmd: "terminal.rename";
  data: TerminalRenameParams;
}

export interface TerminalSealCancelRequest {
  v: 1;
  id: string;
  cmd: "terminal.seal_cancel";
  data: TerminalSealParams;
}

export interface TerminalSealParams {
  id: string;
}

export interface TerminalSealRequest {
  v: 1;
  id: string;
  cmd: "terminal.seal";
  data: TerminalSealParams;
}

export interface TerminalSetHiddenRequest {
  v: 1;
  id: string;
  cmd: "terminal.set_hidden";
  data: TerminalHiddenParams;
}

export interface TerminalUpdatedEvent {
  v: 1;
  seq: number;
  event: "terminal.updated";
  data: Terminal;
}

export interface TermlogChunk {
  data_b64: string;
  offset: number;
  next_offset?: number | null;
  total: number;
}

export interface TermlogHit {
  terminal_id: string;
  seq: number;
  start_ms: number;
  line: string;
}

export interface TermlogList {
  state: "ok" | "disabled" | "failed";
  message?: string | null;
  dropped?: number;
  recordings: TermlogRecording[];
}

export interface TermlogListParams {
  terminal_id?: string | null;
  project_id?: string | null;
  profile?: string | null;
}

export interface TermlogListRequest {
  v: 1;
  id: string;
  cmd: "termlog.list";
  data: TermlogListParams;
}

export interface TermlogReadParams {
  terminal_id: string;
  seq: number;
  offset?: number;
  limit?: number;
}

export interface TermlogReadRequest {
  v: 1;
  id: string;
  cmd: "termlog.read";
  data: TermlogReadParams;
}

export interface TermlogRecording {
  terminal_id: string;
  project_id?: string | null;
  profile: string;
  cwd: string;
  title: string;
  started_ms: number;
  last_ms: number;
  segments: number;
  disk_bytes: number;
  live: boolean;
}

export interface TermlogSearchParams {
  query: string;
  terminal_id?: string | null;
  project_id?: string | null;
  profile?: string | null;
  limit?: number;
}

export interface TermlogSearchRequest {
  v: 1;
  id: string;
  cmd: "termlog.search";
  data: TermlogSearchParams;
}

export interface TermlogSearchResult {
  hits: TermlogHit[];
}

export interface TermlogSegment {
  seq: number;
  start_ms: number;
  end_ms: number;
  disk_bytes: number;
}

export interface TermlogSegments {
  segments: TermlogSegment[];
}

export interface TermlogSegmentsParams {
  terminal_id: string;
}

export interface TermlogSegmentsRequest {
  v: 1;
  id: string;
  cmd: "termlog.segments";
  data: TermlogSegmentsParams;
}

export interface TermlogState {
  state: "ok" | "disabled" | "failed";
  message?: string | null;
  dropped?: number;
}

export interface TermlogStateEvent {
  v: 1;
  seq: number;
  event: "termlog.state";
  data: TermlogState;
}

export interface VaultApplyParams {
  kind: "worker.remove" | "task.status" | "handoff.next_step";
  project_id?: string | null;
  target?: string | null;
  value?: string | null;
  base_sha256: string;
}

export interface VaultApplyRequest {
  v: 1;
  id: string;
  cmd: "vault.apply";
  data: VaultApplyParams;
}

export interface VaultApplyResult {
  status: "written" | "conflict" | "unchanged";
  sha256: string;
  proposal?: VaultProposal | null;
  message?: string | null;
}

export interface VaultDiffLine {
  op: "ctx" | "del" | "add" | "hunk";
  text: string;
}

export interface VaultEditParams {
  kind: "worker.remove" | "task.status" | "handoff.next_step";
  project_id?: string | null;
  target?: string | null;
  value?: string | null;
}

export interface VaultInspectResult {
  path: string;
  mode: "yeni_iskelet" | "taninan_vault" | "taninmayan_dolu";
  is_onedrive?: boolean;
  onedrive_warning?: string | null;
  file_count?: number;
  can_write?: boolean;
  subfolder_suggested?: string | null;
  has_skills?: boolean;
}

export interface VaultProposal {
  kind: "worker.remove" | "task.status" | "handoff.next_step";
  path: string;
  sha256: string;
  diff: VaultDiffLine[];
  truncated?: boolean;
}

export interface VaultProposeRequest {
  v: 1;
  id: string;
  cmd: "vault.propose";
  data: VaultEditParams;
}

export interface WeatherPlace {
  name: string;
  admin1?: string | null;
  country?: string | null;
  country_code?: string | null;
  latitude: number;
  longitude: number;
}

export interface WeatherSearchParams {
  query: string;
}

export interface WeatherSearchRequest {
  v: 1;
  id: string;
  cmd: "weather.search";
  data: WeatherSearchParams;
}

export interface WeatherSearchResult {
  places: WeatherPlace[];
  online: boolean;
  note?: string | null;
}

export interface WeatherSetRequest {
  v: 1;
  id: string;
  cmd: "weather.set";
  data: WeatherPlace;
}

export interface WizardState {
  current_step?: "dil" | "hitap" | "vault" | "kod" | "araclar" | "profil" | "tamam";
  lang?: string;
  user_name?: string;
  vault_root?: string;
  vault_mode?: "yeni_iskelet" | "taninan_vault" | "taninmayan_dolu" | null;
  code_root?: string;
  project_suggestions?: ProjectSuggestion[];
  selected_tools?: string[];
  detected_tools?: WizardToolStatus[];
  skill_profile?: "minimal" | "yazilim" | "web" | "oyun";
  completed?: boolean;
  tanisma_bekliyor?: boolean;
}

export interface WizardToolStatus {
  target: "claude" | "agy" | "codex" | "gemini" | "obsidian";
  state: "yok" | "kurulu" | "eski" | "dogrulanamadi";
  version?: string | null;
  path?: string | null;
  manual_url: string;
}

export interface WorkerLine {
  text: string;
  stale: boolean;
}

export interface Worktree {
  id: string;
  path: string;
  branch?: string | null;
}

export interface WorktreeCommit {
  hash: string;
  subject: string;
  ts: number;
}

export interface WorktreeDiff {
  path: string;
  scope: "work" | "branch";
  diff: string;
  truncated?: boolean;
  binary?: boolean;
}

export interface WorktreeDiffParams {
  project_id: string;
  worktree_id: string;
  scope?: "work" | "branch";
  path: string;
}

export interface WorktreeDiffRequest {
  v: 1;
  id: string;
  cmd: "worktree.diff";
  data: WorktreeDiffParams;
}

export interface WorktreeFile {
  path: string;
  status: string;
  additions?: number | null;
  deletions?: number | null;
  binary?: boolean;
}

export interface WorktreeFiles {
  project_id: string;
  worktree_id: string;
  scope: "work" | "branch";
  files: WorktreeFile[];
  truncated?: boolean;
}

export interface WorktreeFilesParams {
  project_id: string;
  worktree_id: string;
  scope?: "work" | "branch";
}

export interface WorktreeFilesRequest {
  v: 1;
  id: string;
  cmd: "worktree.files";
  data: WorktreeFilesParams;
}

export interface WorktreeInfo {
  id: string;
  path: string;
  branch?: string | null;
  detached: boolean;
  is_main: boolean;
  missing: boolean;
  prunable: boolean;
  locked: boolean;
  lock_reason?: string | null;
  changed?: number | null;
  commit?: WorktreeCommit | null;
  merged?: boolean | null;
  terminals: string[];
  removable: boolean;
  blocked_reason?: string | null;
}

export interface WorktreeList {
  project_id: string;
  available: boolean;
  items: WorktreeInfo[];
  truncated?: boolean;
}

export interface WorktreeListParams {
  project_id: string;
}

export interface WorktreeListRequest {
  v: 1;
  id: string;
  cmd: "worktree.list";
  data: WorktreeListParams;
}

export interface WorktreeOverview {
  project_id: string;
  available: boolean;
  base_branch?: string | null;
  items: WorktreeViewItem[];
  truncated?: boolean;
  partial?: boolean;
  generated_at?: number;
}

export interface WorktreeOverviewParams {
  project_id: string;
  refresh?: boolean;
}

export interface WorktreeOverviewRequest {
  v: 1;
  id: string;
  cmd: "worktree.overview";
  data: WorktreeOverviewParams;
}

export interface WorktreeRemoveParams {
  project_id: string;
  worktree_id: string;
}

export interface WorktreeRemoveRequest {
  v: 1;
  id: string;
  cmd: "worktree.remove";
  data: WorktreeRemoveParams;
}

export interface WorktreeRemoveResult {
  removed: boolean;
  branch_deleted: boolean;
  message: string;
}

export interface WorktreeViewItem {
  info: WorktreeInfo;
  ahead?: number | null;
  behind?: number | null;
  fork_ts?: number | null;
}

export type ControlRequest =
  | HelloRequest
  | SnapshotRequest
  | ProjectGetRequest
  | TerminalOpenRequest
  | TerminalCloseRequest
  | TerminalRenameRequest
  | TerminalFocusRequest
  | ActivityListRequest
  | SettingsGetRequest
  | SettingsSetRequest
  | InboxAppendRequest
  | AccountAddRequest
  | AccountListRequest
  | AccountRemoveRequest
  | AccountRenameRequest
  | AccountSetDefaultRequest
  | AccountSetSwitchRequest
  | AccountAddApiRequest
  | ApiTestRequest
  | ApiSetBudgetRequest
  | ApiSetPausedRequest
  | ApiAckPaidRequest
  | ApiRecordUsageRequest
  | TerminalContinueRequest
  | TerminalSealRequest
  | TerminalSealCancelRequest
  | TerminalSetHiddenRequest
  | RestoreRunRequest
  | RestoreDismissRequest
  | NoteListRequest
  | NoteAddRequest
  | NoteUpdateRequest
  | NoteDeleteRequest
  | NoteMediaAttachRequest
  | NoteMediaDetachRequest
  | NoteMediaSignRequest
  | HistorySearchRequest
  | HistorySessionsRequest
  | HistorySessionRequest
  | HistoryContinueRequest
  | WorktreeListRequest
  | WorktreeRemoveRequest
  | WorktreeOverviewRequest
  | WorktreeFilesRequest
  | WorktreeDiffRequest
  | TemplateListRequest
  | TemplateSaveRequest
  | TemplateDeleteRequest
  | TemplateLaunchRequest
  | TermlogListRequest
  | TermlogSegmentsRequest
  | TermlogReadRequest
  | TermlogSearchRequest
  | VaultProposeRequest
  | VaultApplyRequest
  | DaemonShutdownRequest
  | PanelListRequest
  | PanelGetRequest
  | WeatherSearchRequest
  | WeatherSetRequest
  | IdeaListRequest
  | IdeaAddRequest
  | IdeaUpdateRequest
  | IdeaDeleteRequest
  | IdeaCandidatesRequest
  | IdeaImportRequest
  | SetupStatusRequest
  | SetupInstallRequest
  | SetupCancelRequest
  | SetupConfigureRequest
  | SetupInspectVaultRequest
  | SetupScanCodeProjectsRequest
  | SetupWizardStatusRequest
  | SetupWizardSubmitRequest
  | TanismaGetRequest
  | TanismaSaveDraftRequest
  | TanismaFinishRequest
  | TanismaDismissRequest
  | IcerialSourcesRequest
  | IcerialPreviewRequest
  | IcerialCommitRequest
  | BrowserVisitRecordRequest
  | BrowserVisitRecentRequest
  | BrowserVisitSearchRequest
  | BrowserVisitClearRequest
  | BrowserExclusionsGetRequest
  | BrowserExclusionsSetRequest
  | BrowserPageShareRequest
  | BrowserPageSharedRequest
  | BrowserTabsSyncRequest
  | BrowserAgentExecRequest
  | BrowserAgentReplyRequest
  | BrowserAgentStopRequest
  | ComponentListRequest
  | ComponentStartRequest
  | ComponentStopRequest
  | ComponentRestartRequest
  | ComponentEmergencyStopRequest
  | KasaStatusRequest
  | KasaSetupRequest
  | KasaUnlockRequest
  | KasaUnlockRememberedRequest
  | KasaForgetDeviceRequest
  | KasaLockRequest
  | KasaSettingsRequest
  | KasaChangePasswordRequest
  | KasaListRequest
  | KasaLookupRequest
  | KasaCopyRequest
  | KasaApproveRequest
  | KasaRevokeRequest
  | KasaDeleteRequest
  | KasaImportRequest
  | KasaImportDeleteSourceRequest
  | KasaFillCandidatesRequest
  | KasaFillRequestRequest;

export type ControlResponse =
  | OkResponse
  | ErrorResponse;

export type ControlEvent =
  | ProjectsChangedEvent
  | ProjectUpdatedEvent
  | TerminalOpenedEvent
  | TerminalExitedEvent
  | TerminalUpdatedEvent
  | AgentUpdatedEvent
  | AttentionChangedEvent
  | TasksChangedEvent
  | LimitUpdatedEvent
  | QuotaUpdatedEvent
  | AccountsChangedEvent
  | ActivityAppendedEvent
  | NoteChangedEvent
  | NoteDeletedEvent
  | RestoreChangedEvent
  | TermlogStateEvent
  | ComponentChangedEvent
  | PanelUpdatedEvent
  | IdeasChangedEvent
  | SetupProgressEvent
  | BrowserAgentRequestEvent
  | KasaChangedEvent
  | KasaFillRequestedEvent;

export type TermClientFrame =
  | AttachFrame
  | ResizeFrame;

export type TermServerFrame =
  | ExitFrame
  | ResyncFrame
  | ErrorFrame;

export interface Commands {
  "hello": { params: HelloParams; result: HelloResult };
  "snapshot": { params: Empty; result: Snapshot };
  "project.get": { params: ProjectGetParams; result: ProjectDetail };
  "terminal.open": { params: TerminalOpenParams; result: Terminal };
  "terminal.close": { params: TerminalCloseParams; result: Empty };
  "terminal.rename": { params: TerminalRenameParams; result: Terminal };
  "terminal.focus": { params: TerminalFocusParams; result: Empty };
  "activity.list": { params: ActivityListParams; result: ActivityList };
  "settings.get": { params: Empty; result: SettingsValues };
  "settings.set": { params: SettingsSetParams; result: Empty };
  "inbox.append": { params: InboxAppendParams; result: Empty };
  "account.add": { params: AccountAddParams; result: AccountAddResult };
  "account.list": { params: Empty; result: AccountList };
  "account.remove": { params: AccountIdParams; result: AccountList };
  "account.rename": { params: AccountRenameParams; result: AccountList };
  "account.set_default": { params: AccountIdParams; result: AccountList };
  "account.set_switch": { params: AccountSwitch; result: AccountList };
  "account.add_api": { params: ApiAddParams; result: ApiAddResult };
  "api.test": { params: AccountIdParams; result: ApiTestResult };
  "api.set_budget": { params: ApiBudgetParams; result: AccountList };
  "api.set_paused": { params: ApiPausedParams; result: AccountList };
  "api.ack_paid": { params: AccountIdParams; result: AccountList };
  "api.record_usage": { params: ApiUsageParams; result: ApiUsageResult };
  "terminal.continue": { params: TerminalContinueParams; result: Terminal };
  "terminal.seal": { params: TerminalSealParams; result: Terminal };
  "terminal.seal_cancel": { params: TerminalSealParams; result: Terminal };
  "terminal.set_hidden": { params: TerminalHiddenParams; result: Terminal };
  "restore.run": { params: Empty; result: RestoreResult };
  "restore.dismiss": { params: Empty; result: Empty };
  "note.list": { params: NoteListParams; result: NoteList };
  "note.add": { params: NoteAddParams; result: Note };
  "note.update": { params: NoteUpdateParams; result: Note };
  "note.delete": { params: NoteDeleteParams; result: Empty };
  "note.media_attach": { params: NoteMediaAttachParams; result: Note };
  "note.media_detach": { params: NoteMediaDetachParams; result: Note };
  "note.media_sign": { params: NoteMediaSignParams; result: NoteMediaSigned };
  "history.search": { params: HistorySearchParams; result: HistorySearchResult };
  "history.sessions": { params: HistorySessionsParams; result: HistorySessionList };
  "history.session": { params: HistorySessionParams; result: HistorySessionDetail };
  "history.continue": { params: HistoryContinueParams; result: Terminal };
  "worktree.list": { params: WorktreeListParams; result: WorktreeList };
  "worktree.remove": { params: WorktreeRemoveParams; result: WorktreeRemoveResult };
  "worktree.overview": { params: WorktreeOverviewParams; result: WorktreeOverview };
  "worktree.files": { params: WorktreeFilesParams; result: WorktreeFiles };
  "worktree.diff": { params: WorktreeDiffParams; result: WorktreeDiff };
  "template.list": { params: Empty; result: TemplateList };
  "template.save": { params: TemplateSaveParams; result: TemplateList };
  "template.delete": { params: TemplateDeleteParams; result: TemplateList };
  "template.launch": { params: TemplateLaunchParams; result: Terminal };
  "termlog.list": { params: TermlogListParams; result: TermlogList };
  "termlog.segments": { params: TermlogSegmentsParams; result: TermlogSegments };
  "termlog.read": { params: TermlogReadParams; result: TermlogChunk };
  "termlog.search": { params: TermlogSearchParams; result: TermlogSearchResult };
  "vault.propose": { params: VaultEditParams; result: VaultProposal };
  "vault.apply": { params: VaultApplyParams; result: VaultApplyResult };
  "daemon.shutdown": { params: DaemonShutdownParams; result: Empty };
  "panel.list": { params: Empty; result: DataPanelList };
  "panel.get": { params: DataPanelGetParams; result: DataPanel };
  "weather.search": { params: WeatherSearchParams; result: WeatherSearchResult };
  "weather.set": { params: WeatherPlace; result: WeatherPlace };
  "idea.list": { params: IdeaListParams; result: IdeaList };
  "idea.add": { params: IdeaAddParams; result: Idea };
  "idea.update": { params: IdeaUpdateParams; result: Idea };
  "idea.delete": { params: IdeaDeleteParams; result: Empty };
  "idea.candidates": { params: Empty; result: IdeaCandidateList };
  "idea.import": { params: IdeaImportParams; result: IdeaList };
  "setup.status": { params: Empty; result: SetupStatus };
  "setup.install": { params: SetupInstallParams; result: SetupStatus };
  "setup.cancel": { params: Empty; result: SetupStatus };
  "setup.configure": { params: SetupConfigureParams; result: SetupStatus };
  "setup.inspect_vault": { params: SetupInspectVaultParams; result: VaultInspectResult };
  "setup.scan_code_projects": { params: SetupScanCodeParams; result: SetupScanCodeResult };
  "setup.wizard_status": { params: Empty; result: WizardState };
  "setup.wizard_submit": { params: SetupWizardSubmitParams; result: SetupStatus };
  "tanisma.get": { params: TanismaGetParams; result: TanismaGetResult };
  "tanisma.save_draft": { params: TanismaSaveDraftParams; result: TanismaSaveDraftResult };
  "tanisma.finish": { params: TanismaFinishParams; result: TanismaFinishResult };
  "tanisma.dismiss": { params: TanismaDismissParams; result: TanismaDismissResult };
  "icerial.sources": { params: IcerialSourcesParams; result: IcerialSourcesResult };
  "icerial.preview": { params: IcerialPreviewParams; result: IcerialPreviewResult };
  "icerial.commit": { params: IcerialCommitParams; result: IcerialCommitResult };
  "browser.visit.record": { params: BrowserVisitRecordParams; result: BrowserVisitRecordResult };
  "browser.visit.recent": { params: BrowserVisitRecentParams; result: BrowserVisitList };
  "browser.visit.search": { params: BrowserVisitSearchParams; result: BrowserVisitSearchResult };
  "browser.visit.clear": { params: BrowserVisitClearParams; result: Empty };
  "browser.exclusions.get": { params: Empty; result: BrowserExclusions };
  "browser.exclusions.set": { params: BrowserExclusionsSetParams; result: BrowserExclusions };
  "browser.page.share": { params: BrowserPageShareParams; result: Empty };
  "browser.page.shared": { params: Empty; result: BrowserSharedList };
  "browser.tabs.sync": { params: BrowserTabsSyncParams; result: Empty };
  "browser.agent.exec": { params: BrowserAgentExecParams; result: BrowserAgentExecResult };
  "browser.agent.reply": { params: BrowserAgentReplyParams; result: Empty };
  "browser.agent.stop": { params: BrowserAgentStopParams; result: Empty };
  "component.list": { params: Empty; result: ComponentList };
  "component.start": { params: ComponentNameParams; result: ComponentInfo };
  "component.stop": { params: ComponentNameParams; result: ComponentInfo };
  "component.restart": { params: ComponentNameParams; result: ComponentInfo };
  "component.emergency_stop": { params: Empty; result: ComponentList };
  "kasa.status": { params: Empty; result: KasaStatus };
  "kasa.setup": { params: KasaSetupParams; result: KasaStatus };
  "kasa.unlock": { params: KasaUnlockParams; result: KasaStatus };
  "kasa.unlock_remembered": { params: KasaGrantParams; result: KasaStatus };
  "kasa.forget_device": { params: Empty; result: KasaStatus };
  "kasa.lock": { params: Empty; result: KasaStatus };
  "kasa.settings": { params: KasaSettingsParams; result: KasaStatus };
  "kasa.change_password": { params: KasaChangePasswordParams; result: KasaStatus };
  "kasa.list": { params: KasaListParams; result: KasaEntryList };
  "kasa.lookup": { params: KasaLookupParams; result: KasaLookupResult };
  "kasa.copy": { params: KasaCopyParams; result: KasaCopyResult };
  "kasa.approve": { params: KasaSiteParams; result: Empty };
  "kasa.revoke": { params: KasaSiteParams; result: Empty };
  "kasa.delete": { params: KasaEntryIdParams; result: Empty };
  "kasa.import": { params: KasaImportParams; result: KasaImportResult };
  "kasa.import.delete_source": { params: KasaPathParams; result: Empty };
  "kasa.fill.candidates": { params: KasaFillCandidatesParams; result: KasaFillCandidatesResult };
  "kasa.fill.request": { params: KasaFillRequestParams; result: KasaFillRequestResult };
}

export interface Events {
  "projects.changed": ProjectsChanged;
  "project.updated": ProjectDetail;
  "terminal.opened": Terminal;
  "terminal.exited": TerminalExited;
  "terminal.updated": Terminal;
  "agent.updated": Agent;
  "attention.changed": AttentionChanged;
  "tasks.changed": TasksChanged;
  "limit.updated": Limit;
  "quota.updated": QuotaState;
  "accounts.changed": AccountList;
  "activity.appended": ActivityItem;
  "note.changed": Note;
  "note.deleted": NoteDeleted;
  "restore.changed": RestoreChanged;
  "termlog.state": TermlogState;
  "component.changed": ComponentInfo;
  "panel.updated": DataPanel;
  "ideas.changed": IdeaList;
  "setup.progress": SetupProgress;
  "browser.agent.request": BrowserAgentPrompt;
  "kasa.changed": KasaStatus;
  "kasa.fill.requested": KasaFillPrompt;
}

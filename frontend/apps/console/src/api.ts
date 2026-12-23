// The admin API (backend/api/admin_routes.py). Every change sends X-Admin-Actor for the audit log.
import { fetchEventSource } from "@microsoft/fetch-event-source";
import { ApiError, errorFrom, requestJob } from "@support/brand/http";

export type Period = {
  conversations: number;
  handoffs: number;
  turns: number;
  answered_pct: number | null;
  not_covered_pct: number | null;
  failed_pct: number | null;
  blocked_pct: number | null;
  first_text_p50_ms: number | null;
  first_text_p90_ms: number | null;
  cost_usd: number;
  resolved: number;
  not_resolved: number;
  resolved_pct: number | null;
  response_pct: number | null;
  cost_per_resolved_usd: number | null;
  thumbs_up: number;
  thumbs_down: number;
};

export type ServiceMode = "normal" | "search_only" | "off";

export type ModeState = {
  mode: ServiceMode;
  cause: string | null;
  reason: string | null;
  spent_today_usd: number;
  daily_spend_cap_usd: number | null;
};

export type Ending =
  | "solved"
  | "not_solved"
  | "handed_to_support"
  | "silent_problem"
  | "silent_no_problem"
  | "no_question";

export type Overview = {
  days: number;
  current: Period;
  previous: Period;
  endings: Record<Ending, number>;
  now: { running_turns: number; turns_last_hour: number; failed_last_hour: number; failed_tickets_last_day: number };
  mode: ModeState;
  spend: Spend;
};

type Row = Record<string, string | number | null>;
export type Insights = {
  days: number;
  most_asked_topics: Row[];
  outcomes_by_topic: Row[];
  resolved_by_topic: Row[];
  most_cited_articles: Row[];
  weakest_topics: Row[];
  documentation_gaps: Row[];
  cost_and_latency_by_topic: Row[];
  daily_health: Row[];
};

export type Review = { verdict: Verdict; note: string | null; reviewer_email: string; reviewed_at: string };
export type Verdict = "ok" | "wrong_answer" | "kb_gap" | "guard_issue" | "other";
export type Reason = "thumbs_down" | "withheld" | "ungrounded" | "not_covered" | "uncited" | "failed" | "blocked" | "unrelated_image";

export type QueueItem = {
  turn_id: string;
  conversation_id: string;
  created_at: string;
  topic: string | null;
  outcome: string | null;
  flags: string[];
  reasons: Reason[];
  comment: string | null;
  first_text_ms: number | null;
  cost_usd: number | null;
  cited_article_ids: string[];
  has_transcript: boolean;
  review: Review | null;
};

export type Issue = {
  id: number;
  reason: IssueReason;
  topic: string | null;
  conversation_id: string | null; // set when one risky conversation is the issue
  users: number;
  replies: number;
  opened_at: string;
  last_seen_at: string;
  examples: string[];
};
export type IssueReason = Exclude<Reason, "unrelated_image"> | "self_harm" | "canary_leak" | "high_stakes" | "surge";

/** What candidates ask, in themes named by the model; the numbers are counted by the API. */
export type QuestionAnalysis = {
  created_at: string;
  days: number;
  questions: number;
  total: number;
  summary: string;
  themes: {
    title: string;
    users_want: string;
    suggestion: string;
    questions: number;
    users: number;
    answered: number;
    not_covered: number;
    solved: number;
    not_solved: number;
    articles: { article_id: string; times: number; title: string | null; url: string | null }[];
    examples: string[];
  }[];
};

export type Queue = { items: QueueItem[]; next_cursor: string | null; open_counts: Record<Reason, number> };

export type ConversationDetail = {
  id: string;
  started_at: string;
  ended_at: string | null;
  outcome: string | null;
  handoff_ticket_id: string | null;
  handoff_summary: string | null;
  messages: { id: number; role: "user" | "assistant"; text: string; cited_article_ids: string[]; created_at: string }[];
  turns: {
    id: string;
    created_at: string;
    status: string;
    topic: string | null;
    outcome: string | null;
    flags: string[];
    cited_article_ids: string[];
    first_text_ms: number | null;
    total_ms: number | null;
    cost_usd: number | null;
    review: Review | null;
  }[];
  feedback: { kind: string; turn_id: string | null; rating: number; comment: string | null; created_at: string }[];
};

export type Notice = {
  id: number;
  body: string;
  scope_category_path: string | null;
  show_banner: boolean;
  owner_email: string;
  expires_at: string;
};
export type BlockedArticle = { article_id: string; reason: string; owner_email: string; created_at: string };
export type Snapshots = {
  activation_paused: boolean;
  snapshots: { id: number; created_at: string; article_count: number; is_active: boolean }[];
};
export type AuditEntry = {
  id: number;
  actor_email: string;
  action: string;
  target: string | null;
  details: Record<string, unknown>;
  created_at: string;
};

export type SettingUnit = "usd" | "count" | "share" | "times";

export type RuntimeSetting = {
  name: string;
  label: string;
  help: string;
  unit: SettingUnit;
  minimum: number;
  maximum: number;
  integer: boolean;
  default: number;
  value: number;
  overridden: boolean;
  updated_by: string | null;
  updated_at: string | null;
};

/** One beat of GET /v1/admin/live, every few seconds. */
export type Pulse = {
  now: Overview["now"];
  mode: ModeState;
  last_action_id: number | null;
};

export type ChallengeState = "draft" | "live" | "paused" | "archived";
export type NextPhase = { name: string; when: string } | null;
export type ChallengeRow = {
  id: number;
  title: string;
  organiser: string | null;
  url: string;
  state: ChallengeState;
  status: "upcoming" | "ongoing" | "ended" | "unknown";
  current_phase: string | null;
  next_phase: NextPhase;
  last_checked_at: string | null;
  last_check_result: "created" | "unchanged" | "changed" | "failed" | null;
  last_error: string | null;
  refreshing: boolean;
  pending_review: boolean;
  pending_topics: string[];
  link_count: number;
  has_updates: boolean;
};
export type ChallengePhase = {
  name: string;
  description: string | null;
  starts_at: string | null;
  ends_at: string | null;
  precision: "exact" | "day" | "month" | "tbd";
  source_timezone: string | null;
  source_text: string;
  when: string;
};
export type ChallengeVersion = {
  id: number;
  fetched_at: string;
  review_state: string;
  changed_topics: string[];
  validation: { issues: { code: string; message: string; blocking: boolean }[]; dropped: string[] };
  details: {
    title: string;
    organiser: string | null;
    summary: string;
    facts: { topic: string; text: string; quote: string }[];
    faqs: { question: string; answer: string }[];
  };
  phases: ChallengePhase[];
  status: string;
  current_phase: string | null;
  next_phase: NextPhase;
  reviewed_by: string | null;
  reviewed_at: string | null;
  review_note: string | null;
};
export type ChallengeDetail = {
  id: number;
  title: string;
  organiser: string | null;
  url: string;
  feed_url: string | null;
  links: string[];
  organiser_updates: string | null;
  state: ChallengeState;
  last_checked_at: string | null;
  last_check_result: string | null;
  last_error: string | null;
  created_by: string;
  created_at: string;
  published: ChallengeVersion | null;
  pending: ChallengeVersion | null;
  versions: {
    id: number;
    fetched_at: string;
    content_hash: string;
    review_state: string;
    is_published: boolean;
    reviewed_by: string | null;
    changed_topics: string[];
  }[];
  bot_preview: string | null;
  bot_preview_is_draft: boolean;
};
export type FeedEvent = {
  title: string;
  url: string;
  final_url: string;
  status: string;
  starts_at: string | null;
  ends_at: string | null;
  challenge_id: number | null;
};
export type SubmitOutcome = { outcome: "created" | "already_tracked" | "alias_added"; challenge_id: number; title: string };
export type RefreshOutcome = {
  result: "unchanged" | "changed" | "failed";
  published?: boolean;
  changed_topics?: string[];
  error?: string;
  reverted_to_published?: boolean;
};

export type HandoffGroup = { offered: number; drafted: number; tickets: number; failed: number };
export type HandoffReport = {
  days: number;
  conversations: number;
  offered: number;
  drafted: number;
  tickets: number;
  failed: number;
  ticket_rate_pct: number | null;
  by_trigger: (HandoffGroup & { trigger: string })[];
  about_unanswered: (HandoffGroup & { topic: string | null })[];
  about_staff: (HandoffGroup & { topic: string | null })[];
  by_event: (HandoffGroup & { event: string })[];
  daily: { day: string; offered: number; tickets: number }[];
};

export type SupportRepeat = { topic: string | null; tickets: number; last_at: string; examples: string[] };
export type ArticleSuggestion = { title: string; outline: string[] };
export type Controls = {
  switches: { name: string; label: string; help: string; enabled: boolean; updated_by: string | null }[];
  history: AuditEntry[];
};
export type ActionCount = { day: string; action: string; actor_email: string; count: number };

// The queries the Overview shows; the API has more.
const SHOWN_INSIGHTS = ["most_asked_topics", "documentation_gaps", "most_cited_articles", "daily_health"]
  .map((name) => `only=${name}`)
  .join("&");

class RetryLater extends Error {}

export type SpendUse = "replies" | "analysis" | "event_pages" | "help_articles";
export type ReplyStep = "writing" | "finding" | "question_check" | "fact_check" | "ticket_draft" | "history_summary";
export type CostRow = { day: string; use: SpendUse; step: ReplyStep; model: string; calls: number; cost_usd: number };
export type Spend = { total_usd: number; replies: number; reply_usd: number; rows: CostRow[] };

export type SystemHealth = {
  sync: { status: string; finished_at: string | null } | null;
  failed_pages: { id: number; title: string }[];
  tickets: { connected: boolean; enabled: boolean; sent: number; failed: number };
};

export class AdminApi {
  constructor(
    private readonly base: string,
    private readonly token: string,
    private readonly actor: string,
  ) {}

  /** Slow routes answer 202 first; the result is polled. */
  private request<T>(path: string, init: RequestInit) {
    return requestJob<T>(`${this.base}/v1/admin${path}`, init, (id) => `${this.base}/v1/admin/jobs/${id}`);
  }

  private get<T>(path: string) {
    return this.request<T>(path, { headers: { Authorization: `Bearer ${this.token}` } });
  }

  private change<T>(method: "POST" | "PUT" | "DELETE", path: string, body?: unknown) {
    return this.request<T>(path, {
      method,
      headers: {
        Authorization: `Bearer ${this.token}`,
        "X-Admin-Actor": this.actor,
        ...(body === undefined ? {} : { "Content-Type": "application/json" }),
      },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  }

  get actorEmail() {
    return this.actor;
  }

  overview = (days: number) => this.get<Overview>(`/overview?days=${days}`);
  insights = (days: number) => this.get<Insights>(`/insights?days=${days}&${SHOWN_INSIGHTS}`);
  mode = () => this.get<ModeState>("/mode");
  health = () => this.get<SystemHealth>("/health");
  costs = (days: number) => this.get<Spend>(`/costs?days=${days}`);
  setMode = (mode: ServiceMode, reason: string) => this.change<ModeState>("PUT", "/mode", { mode, reason: reason || null });

  questionAnalysis = () => this.get<QuestionAnalysis | null>("/question-analysis");
  analyseQuestions = () => this.change<QuestionAnalysis>("POST", "/question-analysis");

  issues = () => this.get<Issue[]>("/issues");
  raisedToSupport = () => this.get<SupportRepeat[]>("/issues/support");
  suggestArticle = (id: number) => this.change<ArticleSuggestion>("POST", `/issues/${id}/suggestion`);
  controls = () => this.get<Controls>("/controls");
  setSwitch = (name: string, enabled: boolean) => this.change<Controls>("PUT", `/controls/switches/${name}`, { enabled });
  closeIssue = (id: number) => this.change<void>("POST", `/issues/${id}/close`);

  queue(params: { state: string; reason?: string; topic?: string; days: number; cursor?: string | null }) {
    const query = new URLSearchParams({ state: params.state, days: String(params.days), limit: "40" });
    if (params.reason) query.set("reason", params.reason);
    if (params.topic) query.set("topic", params.topic);
    if (params.cursor) query.set("cursor", params.cursor);
    return this.get<Queue>(`/review-queue?${query}`);
  }
  conversation = (id: string) => this.get<ConversationDetail>(`/conversations/${encodeURIComponent(id)}`);
  review = (turnId: string, verdict: Verdict, note: string) =>
    this.change<void>("PUT", `/turns/${turnId}/review`, { verdict, note: note || null });
  reopen = (turnId: string) => this.change<void>("DELETE", `/turns/${turnId}/review`);

  notices = () => this.get<Notice[]>("/notices");
  addNotice = (notice: { body: string; scope_category_path: string | null; show_banner: boolean; expires_at: string }) =>
    this.change<{ id: number }>("POST", "/notices", { ...notice, owner_email: this.actor });
  removeNotice = (id: number) => this.change<void>("DELETE", `/notices/${id}`);

  blocked = () => this.get<BlockedArticle[]>("/blocked-articles");
  block = (articleId: string, reason: string) =>
    this.change<void>("PUT", `/blocked-articles/${encodeURIComponent(articleId)}`, { reason, owner_email: this.actor });
  unblock = (articleId: string) => this.change<void>("DELETE", `/blocked-articles/${encodeURIComponent(articleId)}`);

  snapshots = () => this.get<Snapshots>("/kb/snapshots");
  rollBack = (id: number) => this.change<unknown>("POST", `/kb/snapshots/${id}/activate`);
  setActivationPaused = (paused: boolean) => this.change<unknown>("PUT", "/kb/activation", { paused });

  handoffs = (days: number) => this.get<HandoffReport>(`/handoffs?days=${days}`);
  challenges = () => this.get<ChallengeRow[]>("/challenges");
  challenge = (id: number) => this.get<ChallengeDetail>(`/challenges/${id}`);
  challengeFeed = () => this.get<FeedEvent[]>("/challenges/feed");
  addChallenge = (url: string) => this.change<SubmitOutcome>("POST", "/challenges", { url });
  refreshChallenge = (id: number) => this.change<RefreshOutcome>("POST", `/challenges/${id}/refresh`);
  reviewChallenge = (id: number, versionId: number, decision: "approve" | "reject", note: string) =>
    this.change<unknown>("POST", `/challenges/${id}/versions/${versionId}/${decision}`, { note: note || null });
  setChallengeUpdates = (id: number, updates: string) =>
    this.change<unknown>("PUT", `/challenges/${id}/updates`, { updates });
  setChallengeState = (id: number, state: Exclude<ChallengeState, "draft">) =>
    this.change<unknown>("PUT", `/challenges/${id}/state`, { state });

  settings = () => this.get<RuntimeSetting[]>("/settings");
  setSetting = (name: string, value: number) => this.change<RuntimeSetting[]>("PUT", `/settings/${name}`, { value });
  resetSetting = (name: string) => this.change<RuntimeSetting[]>("DELETE", `/settings/${name}`);

  /** Follows /live until `signal` aborts, reconnecting after drops and when the server ends the
   * stream (every 30 min). Rejects only on 401/403, which a reconnect can't fix. */
  live(handlers: { onPulse: (pulse: Pulse) => void; onStatus: (live: boolean) => void }, signal: AbortSignal) {
    return fetchEventSource(`${this.base}/v1/admin/live`, {
      headers: { Authorization: `Bearer ${this.token}` },
      signal,
      openWhenHidden: false, // a hidden tab disconnects and catches up when shown again
      async onopen(response) {
        if (!response.ok) throw await errorFrom(response);
        handlers.onStatus(true);
      },
      onmessage(event) {
        if (event.event === "pulse") handlers.onPulse(JSON.parse(event.data) as Pulse);
      },
      onclose() {
        throw new RetryLater();
      },
      onerror(error) {
        handlers.onStatus(false);
        if (error instanceof ApiError && (error.status === 401 || error.status === 403)) throw error;
        return 5000; // ms before reconnecting
      },
    });
  }

  auditSummary = () => this.get<ActionCount[]>("/audit-log/summary");
  audit = (beforeId?: number | null, day?: string) =>
    this.get<{ items: AuditEntry[]; next_before_id: number | null }>(
      `/audit-log?limit=50${beforeId ? `&before_id=${beforeId}` : ""}${day ? `&day=${day}` : ""}`,
    );
}

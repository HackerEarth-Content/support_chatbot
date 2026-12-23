import type { IssueReason } from "./api";

const number = new Intl.NumberFormat("en", { maximumFractionDigits: 0 });
const day = new Intl.DateTimeFormat("en", { day: "numeric", month: "short" });
const dateTime = new Intl.DateTimeFormat("en", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });

export const fmtCount = (value: number | null | undefined) => (value == null ? "–" : number.format(value));
export const fmtPct = (value: number | null | undefined) => (value == null ? "–" : `${value.toFixed(value >= 10 ? 0 : 1)}`);
export const fmtSeconds = (ms: number | null | undefined) => (ms == null ? "–" : (ms / 1000).toFixed(1));
export const fmtUsd = (value: number | null | undefined, digits = 2) => (value == null ? "–" : `$${value.toFixed(digits)}`);
export const fmtDay = (iso: string) => day.format(new Date(`${iso.slice(0, 10)}T00:00:00`));
export const fmtDateTime = (iso: string) => dateTime.format(new Date(iso));

export function fmtAgo(iso: string): string {
  const minutes = Math.round((Date.now() - new Date(iso).getTime()) / 60_000);
  if (minutes < 1) return "just now";
  if (minutes < 60) return `${minutes} min ago`;
  const hours = Math.round(minutes / 60);
  if (hours < 24) return `${hours} h ago`;
  return fmtDateTime(iso);
}

const TOPICS: Record<string, string> = {
  test_access: "Test access",
  proctoring: "Proctoring",
  invites: "Invites",
  test_reports: "Test reports",
  shortlist_results: "Shortlist and results",
  submissions: "Submissions",
  contests_events: "Contests and events",
  team_account: "Team and account",
  ats_integrations: "ATS integrations",
  billing_plans: "Billing and plans",
  test_setup: "Test setup",
  candidate_ide: "Candidate IDE",
  greeting_meta: "Greetings",
  other: "Other",
  unknown: "Unclassified",
};
export const topicLabel = (topic: string | null | undefined) => TOPICS[topic ?? "unknown"] ?? String(topic);

export const REASON_LABELS: Record<string, string> = {
  thumbs_down: "Not solved",
  withheld: "Withheld",
  ungrounded: "Ungrounded",
  not_covered: "Not covered",
  uncited: "No citation",
  failed: "Failed",
  blocked: "Blocked",
  unrelated_image: "Unrelated image",
};

/** What each kind of issue means, and what to do about it. */
export const ISSUE_COPY: Record<IssueReason, { title: string; advice: string }> = {
  self_harm: {
    title: "A user may be at risk of self-harm",
    advice: "They were pointed to a helpline. Follow your safety process.",
  },
  canary_leak: {
    title: "A reply was stopped while leaking the assistant's instructions",
    advice: "The reply was cut off. Tell engineering, with the conversation link.",
  },
  high_stakes: {
    title: "A billing, data or security question wasn't solved",
    advice: "Read the conversation and follow up with the user if needed.",
  },
  thumbs_down: {
    title: "Answers aren't solving the issue",
    advice: "Read a few. If an article is wrong, fix it or block it until it's fixed.",
  },
  withheld: {
    title: "Answers are being withheld",
    advice: "The safety check couldn't confirm them. The articles may be unclear or incomplete.",
  },
  ungrounded: {
    title: "Answers say things the articles don't",
    advice: "Read a few. If users are being misled, pin a notice with the right answer.",
  },
  not_covered: {
    title: "The help centre doesn't cover what people are asking",
    advice: "Pin a notice with the answer now, then ask the docs team for an article.",
  },
  uncited: {
    title: "Answers cite no article",
    advice: "Read a few to see whether an article is missing.",
  },
  failed: {
    title: "Replies are failing",
    advice: "Users get links or an error instead of an answer. Tell engineering.",
  },
  blocked: {
    title: "Many messages are being blocked",
    advice: "Likely misuse. If ordinary questions are blocked, tell engineering.",
  },
  surge: {
    title: "Unusually many people are asking",
    advice: "Check for an outage or a change. A pinned notice can answer everyone.",
  },
};

export const OUTCOME_LABELS: Record<string, string> = {
  answered_cited: "Answered with sources",
  answered_uncited: "Answered, no sources",
  not_covered: "Not covered",
  withheld: "Withheld",
  degraded: "Links only",
  blocked: "Blocked",
  refused: "Refused",
  error: "Error",
};

export const VERDICT_LABELS: Record<string, string> = {
  ok: "Fine as is",
  wrong_answer: "Wrong answer",
  kb_gap: "Help-centre gap",
  guard_issue: "Guard mistake",
  other: "Other",
};

export const ACTION_LABELS: Record<string, string> = {
  challenge_updates_set: "Updated organiser notes",
  mode_set: "Changed service mode",
  notice_pinned: "Pinned a notice",
  notice_removed: "Removed a notice",
  article_blocked: "Blocked an article",
  article_unblocked: "Unblocked an article",
  kb_rolled_back: "Rolled back the help centre",
  kb_activation_paused: "Paused new help-centre content",
  kb_activation_resumed: "Resumed new help-centre content",
  issue_closed: "Closed an issue",
  questions_analysed: "Analysed user questions",
  turn_reviewed: "Reviewed a reply",
  turn_reopened: "Reopened a reply",
  user_erased: "Erased a user's data",
  setting_changed: "Changed a setting",
  setting_reset: "Reset a setting to its default",
  switch_set: "Switched a feature",
  article_suggested: "Drafted an article outline",
  challenge_version_approved: "Approved an event change",
  challenge_version_rejected: "Rejected an event change",
  challenge_refreshed: "Refreshed an event",
  challenge_created: "Added an event",
  challenge_alias_added: "Added an event link",
  challenge_already_tracked: "Re-added an event",
  challenge_live: "Set an event live",
  challenge_paused: "Paused an event",
  challenge_archived: "Archived an event",
};

/** A live setting's value as people read it ("$50", "10%", "3x", "30"). */
export function fmtSetting(unit: string, value: number): string {
  if (unit === "usd") return value === 0 ? "$0 (off)" : `$${value.toLocaleString("en", { maximumFractionDigits: 2 })}`;
  if (unit === "share") return `${+(value * 100).toFixed(2)}%`;
  if (unit === "times") return `${value}x`;
  return String(value);
}

/** What the model spend was used for. They add up to the total. */
export const SPEND_USES = {
  replies: "Candidate replies",
  analysis: "Dashboard analysis",
  event_pages: "Reading event pages",
  help_articles: "Preparing help articles",
} as const;

/** The model work inside one candidate reply. */
export const REPLY_STEPS = {
  writing: "Writing the reply",
  finding: "Finding the answer",
  question_check: "Safety check on the question",
  fact_check: "Fact check on the reply",
  ticket_draft: "Drafting a support ticket",
  history_summary: "Summarising a long chat",
} as const;

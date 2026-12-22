import type { ReactNode } from "react";
import markLight from "@support/brand/assets/he-mark-light.png";
import type { ModeState } from "../api";
import { useLive } from "../live";
import type { OpsStatus } from "../status";

type NavItem = { path: string; label: string; badge?: (s: OpsStatus) => string | null };
const NAV: { group: string; items: NavItem[] }[] = [
  {
    group: "Monitor",
    items: [
      { path: "/", label: "Overview" },
      { path: "/review", label: "Issues", badge: (s) => (s.issues.length ? String(s.issues.length) : null) },
      { path: "/handoffs", label: "Handoffs" },
    ],
  },
  {
    group: "Manage",
    items: [
      { path: "/knowledge", label: "Help centre", badge: (s) => (s.snapshots.activation_paused ? "Paused" : null) },
      { path: "/challenges", label: "Challenges" },
      { path: "/notices", label: "Pinned notices", badge: (s) => (s.notices.length ? String(s.notices.length) : null) },
      { path: "/controls", label: "Controls" },
      { path: "/settings", label: "Settings" },
    ],
  },
  { group: "History", items: [{ path: "/audit", label: "Audit log" }] },
];

const MODE_LABEL: Record<string, string> = { normal: "Assistant on", search_only: "Search only", off: "Assistant off" };

const MODE_BANNER: Record<string, string> = {
  off: "The assistant is off. Users see a message to contact support.",
  search_only: "The assistant is in search-only mode. Users get help-centre links, not answers.",
};

export function Shell({
  route,
  actor,
  mode,
  status,
  onSignOut,
  children,
}: {
  route: string;
  actor: string;
  mode: ModeState | null;
  status: OpsStatus | null;
  onSignOut: () => void;
  children: ReactNode;
}) {
  const { connected, pulse } = useLive();
  const section = "/" + (route.split("/")[1] ?? "");
  const current = section === "/conversations" ? "/review" : section;
  return (
    <div className="shell">
      <a className="skip-link" href="#main" onClick={(e) => (e.preventDefault(), document.getElementById("main")?.focus())}>
        Skip to content
      </a>
      <aside className="sidebar">
        <div className="sidebar-brand">
          <img className="sidebar-mark" src={markLight} alt="" width={32} height={32} />
          <div>
            <span className="sidebar-name">HackerEarth</span>
            <span className="sidebar-product">Support ops</span>
          </div>
        </div>
        <nav aria-label="Sections">
          {NAV.map(({ group, items }) => (
            <div key={group} className="nav-group">
              <p className="nav-group-label">{group}</p>
              <ul>
                {items.map((item) => {
                  const badge = status && item.badge?.(status);
                  return (
                    <li key={item.path}>
                      <a href={`#${item.path}`} aria-current={current === item.path ? "page" : undefined}>
                        {item.label}
                        {badge && <span className="nav-badge">{badge}</span>}
                      </a>
                    </li>
                  );
                })}
              </ul>
            </div>
          ))}
        </nav>
        <div className="sidebar-foot">
          {mode && (
            <a className="sidebar-mode" href="#/controls" data-mode={mode.mode}>
              <span className="sidebar-mode-dot" aria-hidden="true" />
              {MODE_LABEL[mode.mode]}
            </a>
          )}
          <span className="live-status" data-live={connected} role="status">
            <span className="live-status-dot" aria-hidden="true" />
            {connected ? "Live" : pulse ? "Reconnecting" : "Connecting"}
          </span>
          <span className="sidebar-actor" title={actor}>
            {actor}
          </span>
          <button type="button" className="sidebar-signout" onClick={onSignOut}>
            Sign out
          </button>
        </div>
      </aside>
      <div className="main-column">
        {mode && mode.mode !== "normal" && (
          <div className="mode-banner" data-mode={mode.mode} role="status">
            <p>
              {MODE_BANNER[mode.mode]}
              {mode.cause === "spend_cap" && " The daily spend cap was reached; it resets at midnight UTC."}
            </p>
            <a href="#/controls">Open controls</a>
          </div>
        )}
        <main id="main" tabIndex={-1}>
          {children}
        </main>
      </div>
    </div>
  );
}

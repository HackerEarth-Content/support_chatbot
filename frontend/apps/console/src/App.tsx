import { useCallback, useEffect, useMemo, useState } from "react";
import { AdminApi, type ModeState } from "./api";
import { LiveProvider, useLive } from "./live";
import { Shell } from "./components/Shell";
import { useRoute } from "./hooks";
import { Audit } from "./pages/Audit";
import { ChallengeView, Challenges } from "./pages/Challenges";
import { Costs } from "./pages/Costs";
import { Handoffs } from "./pages/Handoffs";
import { Controls } from "./pages/Controls";
import { Conversation } from "./pages/Conversation";
import { Issues } from "./pages/Issues";
import { Knowledge } from "./pages/Knowledge";
import { Notices } from "./pages/Notices";
import { Overview } from "./pages/Overview";
import { Review } from "./pages/Review";
import { Settings } from "./pages/Settings";
import { SignIn, type Session } from "./pages/SignIn";
import { useOpsStatus } from "./status";

const SESSION_KEY = "ops:session"; // sessionStorage: cleared when the tab closes
const API_BASE = (import.meta.env.VITE_API_BASE ?? "").replace(/\/$/, "");

function readSession(): Session | null {
  try {
    const value = JSON.parse(sessionStorage.getItem(SESSION_KEY) ?? "null");
    return value?.token && value?.actor ? value : null;
  } catch {
    return null;
  }
}

export function App() {
  const [session, setSession] = useState<Session | null>(readSession);
  const [days, setDays] = useState(7);
  const route = useRoute();
  const api = useMemo(() => (session ? new AdminApi(API_BASE, session.token, session.actor) : null), [session]);

  const signIn = (value: Session) => {
    sessionStorage.setItem(SESSION_KEY, JSON.stringify(value));
    setSession(value);
  };
  const signOut = useCallback(() => {
    sessionStorage.removeItem(SESSION_KEY);
    setSession(null);
  }, []);

  if (!api || !session) return <SignIn apiBase={API_BASE} onSignedIn={signIn} />;

  return (
    <LiveProvider api={api} onUnauthorized={signOut}>
      <Console api={api} actor={session.actor} route={route} days={days} onDays={setDays} onSignOut={signOut} />
    </LiveProvider>
  );
}

function Console({
  api,
  actor,
  route,
  days,
  onDays,
  onSignOut,
}: {
  api: AdminApi;
  actor: string;
  route: string;
  days: number;
  onDays: (d: number) => void;
  onSignOut: () => void;
}) {
  // The mode shown everywhere: from the live stream, or what this tab just set.
  const { pulse } = useLive();
  const [justSet, setJustSet] = useState<ModeState | null>(null);
  useEffect(() => setJustSet(null), [pulse]);
  const mode = justSet ?? pulse?.mode ?? null;
  const status = useOpsStatus(api).data;

  useEffect(() => {
    document.getElementById("main")?.focus({ preventScroll: true });
    window.scrollTo(0, 0);
  }, [route]);

  const [path = "/", query = ""] = route.split("?");
  const params = new URLSearchParams(query);
  const [, section, id] = path.split("/");

  let page;
  switch (section) {
    case "review":
      page =
        id === "replies" ? (
          <Review key={query} api={api} initialReason={params.get("reason")} topic={params.get("topic")} />
        ) : (
          <Issues api={api} focus={Number(params.get("issue")) || undefined} />
        );
      break;
    case "conversations":
      page = id ? <Conversation api={api} id={id} focusTurn={params.get("turn")} /> : <Issues api={api} />;
      break;
    case "knowledge":
      page = <Knowledge api={api} prefillBlock={params.get("block")} />;
      break;
    case "handoffs":
      page = <Handoffs api={api} />;
      break;
    case "challenges":
      page = id ? <ChallengeView key={id} api={api} id={Number(id)} /> : <Challenges api={api} />;
      break;
    case "notices":
      page = <Notices api={api} />;
      break;
    case "controls":
      page = <Controls api={api} mode={mode} onModeChanged={setJustSet} />;
      break;
    case "costs":
      page = <Costs api={api} />;
      break;
    case "settings":
      page = <Settings api={api} />;
      break;
    case "audit":
      page = <Audit api={api} />;
      break;
    default:
      page = <Overview api={api} days={days} onDays={onDays} status={status} />;
  }

  return (
    <Shell route={path} actor={actor} mode={mode} status={status} onSignOut={onSignOut}>
      {page}
    </Shell>
  );
}

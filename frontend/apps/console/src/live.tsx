import { createContext, useContext, useEffect, useState, type ReactNode } from "react";
import type { AdminApi, Pulse } from "./api";

type Live = {
  pulse: Pulse | null;
  connected: boolean;
  beats: number; // pulses received since the console opened
  changes: number; // times the newest audit-log entry moved after the first pulse
};

const LiveContext = createContext<Live>({ pulse: null, connected: false, beats: 0, changes: 0 });

/** One live connection for the whole console; pages read it with useLive / useLiveKey. */
export function LiveProvider({ api, onUnauthorized, children }: { api: AdminApi; onUnauthorized: () => void; children: ReactNode }) {
  const [live, setLive] = useState<Live>({ pulse: null, connected: false, beats: 0, changes: 0 });

  useEffect(() => {
    const controller = new AbortController();
    api
      .live(
        {
          onPulse: (pulse) =>
            setLive((l) => ({
              pulse,
              connected: true,
              beats: l.beats + 1,
              changes: l.pulse && l.pulse.last_action_id !== pulse.last_action_id ? l.changes + 1 : l.changes,
            })),
          onStatus: (connected) => setLive((l) => ({ ...l, connected })),
        },
        controller.signal,
      )
      .catch(() => !controller.signal.aborted && onUnauthorized());
    return () => controller.abort();
  }, [api, onUnauthorized]);

  return <LiveContext.Provider value={live}>{children}</LiveContext.Provider>;
}

export const useLive = () => useContext(LiveContext);

/**
 * A value to put in a page's load dependencies. It changes when anyone records a change (a new
 * audit-log entry), so every open console shows the same state; with `everyBeats` it also
 * changes on a timer, for numbers that move on their own (about 5 s a beat).
 */
export function useLiveKey(everyBeats?: number): string {
  const { changes, beats } = useLive();
  return `${changes}:${everyBeats ? Math.floor(beats / everyBeats) : 0}`;
}

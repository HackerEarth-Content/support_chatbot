// Links being added. Kept outside the page, so you can click several, leave and come back.
import { useSyncExternalStore } from "react";
import type { AdminApi, SubmitOutcome } from "./api";

export type Add = { url: string; name: string } & (
  | { status: "adding" }
  | { status: "done"; outcome: SubmitOutcome }
  | { status: "failed"; error: string }
);

let adds: Add[] = [];
const listeners = new Set<() => void>();
const set = (next: Add[]) => {
  adds = next;
  listeners.forEach((listener) => listener());
};
const update = (add: Add) => set(adds.map((a) => (a.url === add.url ? add : a)));

export function queueAdd(api: Pick<AdminApi, "addChallenge">, url: string, name = url) {
  if (adds.some((a) => a.url === url && a.status === "adding")) return;
  set([{ url, name, status: "adding" }, ...adds.filter((a) => a.url !== url)]);
  api.addChallenge(url).then(
    (outcome) => update({ url, name: outcome.title, status: "done", outcome }),
    (error: unknown) => update({ url, name, status: "failed", error: error instanceof Error ? error.message : String(error) }),
  );
}

export const clearFinishedAdds = () => set(adds.filter((a) => a.status === "adding"));

const subscribe = (listener: () => void) => {
  listeners.add(listener);
  return () => void listeners.delete(listener);
};
export const useAdds = () => useSyncExternalStore(subscribe, () => adds);

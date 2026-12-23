// Console-wide status for the sidebar badges and the overview's "needs attention" list: one
// fetch, refreshed about once a minute and whenever anyone records a change.
import type { AdminApi, AuditEntry, Issue, Notice, Snapshots } from "./api";
import { useResource } from "./hooks";
import { useLiveKey } from "./live";

export type OpsStatus = {
  issues: Issue[];
  notices: Notice[];
  snapshots: Snapshots;
  blockedCount: number;
  toReview: number;
  recent: AuditEntry[];
};

export function useOpsStatus(api: AdminApi) {
  const refresh = useLiveKey(12);
  return useResource<OpsStatus>(async () => {
    const [issues, notices, snapshots, blocked, audit, challenges] = await Promise.all([
      api.issues(),
      api.notices(),
      api.snapshots(),
      api.blocked(),
      api.audit(),
      api.challenges(),
    ]);
    return {
      issues,
      notices,
      snapshots,
      blockedCount: blocked.length,
      toReview: challenges.filter((c) => c.pending_review).length,
      recent: audit.items.slice(0, 6),
    };
  }, [api, refresh]);
}

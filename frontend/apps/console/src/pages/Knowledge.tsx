import { useState } from "react";
import type { AdminApi } from "../api";
import { ConfirmDialog, ErrorNote, Loading, Panel, Tag, errorMessage } from "../components/ui";
import { fmtCount, fmtDateTime } from "../format";
import { useResource } from "../hooks";
import { useLiveKey } from "../live";

export function Knowledge({ api, prefillBlock }: { api: AdminApi; prefillBlock: string | null }) {
  const changes = useLiveKey();
  const snapshots = useResource(() => api.snapshots(), [api, changes]);
  const blocked = useResource(() => api.blocked(), [api, changes]);
  const [rollbackTo, setRollbackTo] = useState<number | null>(null);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<{ text: string; error: boolean } | null>(null);
  const [articleId, setArticleId] = useState(prefillBlock ?? "");
  const [reason, setReason] = useState("");

  const act = async (work: () => Promise<unknown>, done: string, reload: () => void) => {
    setBusy(true);
    setMessage(null);
    try {
      await work();
      setMessage({ text: done, error: false });
      reload();
      return true;
    } catch (e) {
      setMessage({ text: errorMessage(e), error: true });
      return false;
    } finally {
      setBusy(false);
    }
  };

  const active = snapshots.data?.snapshots.find((s) => s.is_active);

  return (
    <div className="page">
      <header className="page-head">
        <div>
          <p className="eyebrow">Help centre</p>
          <h1>What the assistant reads</h1>
          <p className="page-lead">
            The assistant answers from a snapshot of the help centre, synced on a schedule. Roll back a bad sync, or
            block one article; both apply to the next message.
          </p>
        </div>
      </header>
      {message && (
        <p className={message.error ? "form-error banner-note" : "form-ok banner-note"} role={message.error ? "alert" : "status"}>
          {message.text}
        </p>
      )}

      <Panel
        title="Snapshots"
        description={active ? `Serving snapshot ${active.id} with ${fmtCount(active.article_count)} articles.` : undefined}
        actions={
          snapshots.data?.activation_paused ? (
            <button
              type="button"
              className="btn-link"
              disabled={busy}
              onClick={() => void act(() => api.setActivationPaused(false), "New help-centre content will be used again.", snapshots.reload)}
            >
              Resume new content
            </button>
          ) : null
        }
      >
        {snapshots.data?.activation_paused && (
          <p className="callout" data-tone="warning">
            New content is paused: syncs keep running but don't replace the snapshot in use. Resume once the help
            centre is fixed.
          </p>
        )}
        {snapshots.error != null && <ErrorNote error={snapshots.error} onRetry={snapshots.reload} />}
        {snapshots.loading && !snapshots.data && <Loading />}
        {snapshots.data && (
          <div className="table-scroll">
            <table className="table">
              <thead>
                <tr>
                  <th scope="col">Snapshot</th>
                  <th scope="col">Synced</th>
                  <th scope="col" className="num">Articles</th>
                  <th scope="col">
                    <span className="visually-hidden">Action</span>
                  </th>
                </tr>
              </thead>
              <tbody>
                {snapshots.data.snapshots.slice(0, 15).map((s) => (
                  <tr key={s.id}>
                    <th scope="row">
                      {s.id} {s.is_active && <Tag tone="success">In use</Tag>}
                    </th>
                    <td>{fmtDateTime(s.created_at)}</td>
                    <td className="num">{fmtCount(s.article_count)}</td>
                    <td className="cell-action">
                      {!s.is_active && (
                        <button type="button" className="btn-link" onClick={() => setRollbackTo(s.id)}>
                          Roll back to this
                        </button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Panel>

      <Panel title="Blocked articles" description="Blocked articles are never read or cited, whatever the snapshot says.">
        <form
          className="inline-form"
          onSubmit={(e) => {
            e.preventDefault();
            void act(() => api.block(articleId.trim(), reason.trim()), `Article ${articleId.trim()} is blocked.`, blocked.reload).then(
              (ok) => ok && (setArticleId(""), setReason("")),
            );
          }}
        >
          <div className="field">
            <label htmlFor="block-id">HubSpot article id</label>
            <input
              id="block-id"
              inputMode="numeric"
              pattern="\d{1,20}"
              required
              value={articleId}
              onChange={(e) => setArticleId(e.target.value)}
            />
          </div>
          <div className="field field-grow">
            <label htmlFor="block-reason">Reason</label>
            <input id="block-reason" required maxLength={500} value={reason} onChange={(e) => setReason(e.target.value)} />
          </div>
          <button type="submit" className="btn-primary" disabled={busy}>
            Block article
          </button>
        </form>
        {blocked.error != null && <ErrorNote error={blocked.error} onRetry={blocked.reload} />}
        {blocked.data && blocked.data.length === 0 && <p className="empty-note">No articles are blocked.</p>}
        {blocked.data && blocked.data.length > 0 && (
          <div className="table-scroll">
            <table className="table">
              <thead>
                <tr>
                  <th scope="col">Article</th>
                  <th scope="col">Reason</th>
                  <th scope="col">Blocked by</th>
                  <th scope="col">
                    <span className="visually-hidden">Action</span>
                  </th>
                </tr>
              </thead>
              <tbody>
                {blocked.data.map((b) => (
                  <tr key={b.article_id}>
                    <th scope="row" className="mono">
                      {b.article_id}
                    </th>
                    <td>{b.reason}</td>
                    <td>
                      {b.owner_email}
                      <span className="cell-sub">{fmtDateTime(b.created_at)}</span>
                    </td>
                    <td className="cell-action">
                      <button
                        type="button"
                        className="btn-link"
                        disabled={busy}
                        onClick={() => void act(() => api.unblock(b.article_id), `Article ${b.article_id} is back in use.`, blocked.reload)}
                      >
                        Unblock
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Panel>

      <ConfirmDialog
        open={rollbackTo !== null}
        title={`Roll back to snapshot ${rollbackTo}?`}
        confirmLabel="Roll back"
        busy={busy}
        onCancel={() => setRollbackTo(null)}
        onConfirm={() =>
          void act(() => api.rollBack(rollbackTo!), `Serving snapshot ${rollbackTo}. New content is paused.`, snapshots.reload).then(() =>
            setRollbackTo(null),
          )
        }
      >
        <p>
          The assistant switches to this snapshot on the next message, and new help-centre content stays paused until
          you resume it.
        </p>
      </ConfirmDialog>
    </div>
  );
}

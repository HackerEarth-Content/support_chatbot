import { useState } from "react";
import type { AdminApi, QuestionAnalysis } from "../api";
import { fmtAgo, fmtCount } from "../format";
import { useResource } from "../hooks";
import { useLiveKey } from "../live";
import { ErrorNote, Loading, Panel } from "./ui";

/** The AI's reading of what users ask: themes, how each is answered, where answers point. */
export function Asking({ api }: { api: AdminApi }) {
  const refresh = useLiveKey(12);
  const analysis = useResource(api.questionAnalysis, [api, refresh]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const data = analysis.data;

  const run = async () => {
    setBusy(true);
    setError(null);
    try {
      await api.analyseQuestions();
      analysis.reload();
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  };

  return (
    <Panel
      title="What users are asking"
      description={
        data
          ? `AI analysis of ${data.total > data.questions ? `the newest ${fmtCount(data.questions)} of ${fmtCount(data.total)}` : fmtCount(data.questions)} customer questions over ${data.days} days, updated ${fmtAgo(data.created_at)}. Candidates' questions aren't stored, so they count only under Topics.`
          : "AI analysis of customer questions, updated once a day"
      }
      actions={
        <button type="button" className="btn-link" disabled={busy} onClick={() => void run()}>
          {busy ? "Analysing" : "Analyse now"}
        </button>
      }
    >
      {error != null && <ErrorNote error={error} />}
      {analysis.error != null && <ErrorNote error={analysis.error} onRetry={analysis.reload} />}
      {data ? (
        <>
          <p className="asking-summary">{data.summary}</p>
          {data.themes.length > 0 && <Themes themes={data.themes} />}
        </>
      ) : (
        analysis.error == null &&
        (analysis.loading ? <Loading /> : <p className="empty-note">No analysis yet. It runs once a day, or start one now.</p>)
      )}
    </Panel>
  );
}

function Themes({ themes }: { themes: QuestionAnalysis["themes"] }) {
  return (
    <div className="table-scroll">
      <table className="table asking">
        <thead>
          <tr>
            <th scope="col">Theme</th>
            <th scope="col" className="num">
              Questions
            </th>
            <th scope="col">How it went</th>
            <th scope="col">Answers lead to</th>
            <th scope="col">Suggested next step</th>
          </tr>
        </thead>
        <tbody>
          {themes.map((theme) => (
            <tr key={theme.title}>
              <th scope="row">
                {theme.title}
                <span className="cell-sub">{theme.users_want}</span>
              </th>
              <td className="num">
                {fmtCount(theme.questions)}
                <span className="cell-sub">
                  {fmtCount(theme.users)} {theme.users === 1 ? "user" : "users"}
                </span>
              </td>
              <td>
                {Math.round((theme.answered / theme.questions) * 100)}% answered with a source
                <span className="cell-sub">
                  {[
                    theme.not_covered > 0 && `${fmtCount(theme.not_covered)} not covered`,
                    theme.solved > 0 && `${fmtCount(theme.solved)} said solved`,
                    theme.not_solved > 0 && `${fmtCount(theme.not_solved)} said not solved`,
                  ]
                    .filter(Boolean)
                    .join(", ")}
                </span>
              </td>
              <td>
                {theme.articles.length === 0 ? (
                  "No article"
                ) : (
                  <ul className="asking-articles">
                    {theme.articles.map((a) => (
                      <li key={a.article_id}>
                        {a.url ? (
                          <a href={a.url} target="_blank" rel="noopener noreferrer">
                            {a.title ?? a.article_id}
                          </a>
                        ) : (
                          (a.title ?? a.article_id)
                        )}{" "}
                        <span className="topic-share">
                          {fmtCount(a.times)} {a.times === 1 ? "time" : "times"}
                        </span>
                      </li>
                    ))}
                  </ul>
                )}
              </td>
              <td>
                {theme.suggestion}
                <span className="cell-sub asking-examples">
                  {theme.examples.map((id, i) => (
                    <a key={id} href={`#/conversations/${id}`} aria-label={`${theme.title}, example ${i + 1}`}>
                      Example {i + 1}
                    </a>
                  ))}
                </span>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

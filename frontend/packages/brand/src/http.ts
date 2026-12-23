/** An HTTP error from the API, with the server's message (FastAPI's `detail`) when it sent one. */
export class ApiError extends Error {
  readonly status: number;
  readonly retryAfterSeconds: number | null;

  constructor(status: number, message: string, retryAfterSeconds: number | null = null) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.retryAfterSeconds = retryAfterSeconds;
  }
}

export async function errorFrom(response: Response): Promise<ApiError> {
  let message = response.statusText || `HTTP ${response.status}`;
  try {
    const body = (await response.json()) as { detail?: unknown };
    if (typeof body.detail === "string") message = body.detail;
    else if (Array.isArray(body.detail) && body.detail[0]?.msg) message = String(body.detail[0].msg);
  } catch {
    // not JSON: keep the status text
  }
  const retryAfter = Number(response.headers.get("Retry-After"));
  return new ApiError(response.status, message, Number.isFinite(retryAfter) && retryAfter > 0 ? retryAfter : null);
}

/** fetch + JSON with the API's error shape; 204 returns undefined. */
export async function requestJson<T>(url: string, init: RequestInit): Promise<T> {
  const response = await fetch(url, init);
  if (!response.ok) throw await errorFrom(response);
  if (response.status === 204) return undefined as T;
  return (await response.json()) as T;
}

const MAX_POLL_MS = 15 * 60_000;

/** requestJson for a slow route: it answers 202 {job_id} and the result is polled at `jobUrl`,
 * backing off to every 4 s so polling stays inside the read rate limit. */
export async function requestJob<T>(url: string, init: RequestInit, jobUrl: (jobId: string) => string): Promise<T> {
  let response = await fetch(url, init);
  const started = Date.now();
  // Every second while an answer is likely soon (a ticket takes at most 5 s), then slower.
  for (let wait = 1000; response.status === 202; wait = Date.now() - started < 6000 ? 1000 : Math.min(4000, wait + 1000)) {
    const { job_id } = (await response.json()) as { job_id: string };
    if (Date.now() - started > MAX_POLL_MS) throw new ApiError(504, "This is taking too long. Try again later.");
    await new Promise((resolve) => setTimeout(resolve, wait));
    response = await fetch(jobUrl(job_id), { headers: init.headers, signal: init.signal });
  }
  if (!response.ok) throw await errorFrom(response);
  if (response.status === 204) return undefined as T;
  return (await response.json()) as T;
}

export const isNetworkError = (error: unknown): boolean => error instanceof TypeError;

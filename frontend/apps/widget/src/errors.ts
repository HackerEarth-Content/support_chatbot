import { ApiError, isNetworkError } from "@support/brand/http";
import { ScreenshotError } from "./screenshot";

/** "45 seconds", "3 minutes" or "7 hours", rounded up so nobody retries too early. */
export function waitCopy(seconds: number): string {
  const [size, unit] = seconds < 60 ? [1, "second"] : seconds < 3600 ? [60, "minute"] : [3600, "hour"];
  const count = Math.ceil(seconds / size);
  return `${count} ${unit}${count === 1 ? "" : "s"}`;
}

/** What went wrong and what to do, in the widget's voice. */
export function errorCopy(error: unknown): string {
  if (error instanceof ScreenshotError) return error.message;
  if (isNetworkError(error) || (error instanceof Error && error.message === "connection_lost")) {
    return "The connection dropped before the reply finished. Check your connection and send it again.";
  }
  if (error instanceof Error && error.message === "bot_check") {
    return "Couldn't check that you're a person. Reload the page and try again.";
  }
  if (!(error instanceof ApiError)) return "Something went wrong. Send your message again.";
  switch (error.status) {
    case 401:
      return "Your session has expired. Reload the page to keep chatting.";
    case 403:
      return "Couldn't check that you're a person. Reload the page and try again.";
    case 404:
      return "This chat has expired. Start a new one to keep going.";
    case 409:
      return error.message.includes("ended")
        ? "This conversation has ended. Start a new one to keep going."
        : "The last reply is still being written. Wait for it, then send again.";
    case 413:
      return "That screenshot is too large. Attach one under 5 MB.";
    case 422:
      return error.message.toLowerCase().includes("image") || error.message.toLowerCase().includes("screenshot")
        ? `That screenshot couldn't be used: ${error.message}`
        : "That message couldn't be sent. Shorten it and try again.";
    case 429:
      if (error.message.includes("Image limit")) return "This chat takes no more images. Send your question without one.";
      return error.message.includes("turn limit")
        ? "This conversation has reached its message limit. Start a new one to keep going."
        : `You've reached the limit for now. Try again in ${waitCopy(error.retryAfterSeconds ?? 30)}.`;
    case 503:
      return `The assistant is busy right now. Try again in ${waitCopy(error.retryAfterSeconds ?? 10)}.`;
    default:
      return "Something went wrong on our side. Send your message again.";
  }
}

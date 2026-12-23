import { flushSync } from "react-dom";

/** Runs a screen change so the question box glides to its new place (see widget.css). Older
 *  browsers, and people who ask for less motion, get the change at once. */
export async function transition(change: () => void) {
  if (!document.startViewTransition || matchMedia("(prefers-reduced-motion: reduce)").matches) return change();
  await document.startViewTransition(() => flushSync(change)).updateCallbackDone;
}

// embed.js: the host page's loader. It adds the "Ask AI" launcher and the widget iframe. The
// widget gets its own anonymous session; the host page passes no identity.
//
//   <script type="module" src="https://support.example/embed.js"></script>
//   <script>
//     HackerEarthSupport.mount({
//       widgetUrl: "https://support.example/widget.html",
//       apiBase: "https://api.support.example",
//       supportUrl: "https://www.hackerearth.com/support/",   // optional
//       question: "Test link not opening?",                   // optional, shown above the button
//     });
//   </script>

type MountOptions = {
  widgetUrl: string;
  apiBase: string;
  supportUrl?: string;
  label?: string;
  /** One question for this page, asked in one tap. */
  question?: string;
};

const STYLE = `
.hes-launcher{position:fixed;right:24px;bottom:24px;z-index:2147483000;display:inline-flex;align-items:center;gap:8px;
  min-height:56px;padding:0 22px;border:0;border-radius:100px;background:#020109;color:#fff;cursor:pointer;
  font:600 16px/1 "Geist Variable","Geist",system-ui,sans-serif;box-shadow:0 8px 24px rgba(2,1,9,.18);transform-origin:right bottom;transition:transform .2s cubic-bezier(.22,1,.36,1),box-shadow .2s ease}
.hes-launcher:hover{transform:scale(1.08);box-shadow:0 12px 32px rgba(2,1,9,.28)}.hes-launcher:active{transform:scale(.97)}
.hes-question{position:fixed;right:24px;bottom:92px;z-index:2147483000;max-width:calc(100vw - 48px);min-height:44px;padding:8px 16px;
  border:1px solid #020109;border-radius:100px;background:#fff;color:#020109;cursor:pointer;
  font:500 15px/1.3 "Geist Variable","Geist",system-ui,sans-serif;box-shadow:0 8px 24px rgba(2,1,9,.14)}
.hes-launcher:focus-visible,.hes-question:focus-visible{outline:none;box-shadow:0 0 0 2px #fff,0 0 0 4px #13255d}
.hes-launcher[aria-expanded="true"]{display:none}
.hes-frame{position:fixed;right:24px;bottom:24px;z-index:2147483001;width:400px;height:min(680px,calc(100dvh - 48px));
  border:1px solid rgba(2,1,9,.1);border-radius:20px;background:#fbf9f3;box-shadow:0 24px 64px rgba(2,1,9,.18);
  opacity:0;transform:translateY(12px) scale(.96);transform-origin:right bottom;pointer-events:none;
  transition:opacity .22s ease,transform .3s cubic-bezier(.22,1,.36,1)}
.hes-frame[data-open="true"]{opacity:1;transform:none;pointer-events:auto}
@media (max-width:520px){.hes-frame{inset:0;width:100%;height:100dvh;border:0;border-radius:0}}
@media (prefers-reduced-motion:reduce){.hes-launcher,.hes-frame{transition:none}}`;

function mount(options: MountOptions): { open: (question?: string) => void; close: () => void } {
  const widget = new URL(options.widgetUrl, location.href);
  widget.searchParams.set("host", location.origin);
  // Which page the help was opened on (an event page scopes questions to that event). Path only:
  // a query string could carry tokens.
  widget.searchParams.set("page", location.origin + location.pathname);

  const style = document.createElement("style");
  style.textContent = STYLE;
  document.head.append(style);

  const launcher = document.createElement("button");
  launcher.type = "button";
  launcher.className = "hes-launcher";
  launcher.setAttribute("aria-expanded", "false");
  launcher.setAttribute("aria-controls", "hes-frame");
  launcher.innerHTML =
    '<svg width="26" height="26" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linejoin="round" aria-hidden="true"><path d="M4 5h16v11H9l-5 4V5Z"/></svg>';
  launcher.append(document.createTextNode(options.label ?? "Ask AI"));

  const frame = document.createElement("iframe");
  frame.id = "hes-frame";
  frame.className = "hes-frame";
  frame.title = "HE Support AI";
  frame.src = widget.href;
  frame.setAttribute("data-open", "false");
  frame.setAttribute("allow", "clipboard-write");
  frame.setAttribute("sandbox", "allow-scripts allow-same-origin allow-forms allow-popups allow-popups-to-escape-sandbox");

  const chip = document.createElement("button");
  chip.type = "button";
  chip.className = "hes-question";
  chip.textContent = options.question ?? "";

  let ready = false; // the widget is listening
  let pending: string | null = null; // asked before it was
  const open = (question?: string) => {
    chip.remove(); // offered until the panel has been opened once
    frame.setAttribute("data-open", "true");
    launcher.setAttribute("aria-expanded", "true");
    frame.focus();
    if (ready) frame.contentWindow?.postMessage({ type: "hes:opened", ask: question }, widget.origin);
    else pending = question ?? pending;
  };
  const close = () => {
    frame.setAttribute("data-open", "false");
    launcher.setAttribute("aria-expanded", "false");
    launcher.focus();
  };
  launcher.addEventListener("click", () => open());
  chip.addEventListener("click", () => open(options.question));

  window.addEventListener("message", (event) => {
    if (event.origin !== widget.origin || event.source !== frame.contentWindow) return;
    const data = event.data as { type?: string };
    const reply = (message: Record<string, unknown>) => frame.contentWindow?.postMessage(message, widget.origin);
    if (data.type === "hes:ready") {
      ready = true;
      reply({
        ask: pending,
        type: "hes:config",
        apiBase: options.apiBase,
        supportUrl: options.supportUrl ?? null,
        open: frame.getAttribute("data-open") === "true", // opened before the frame had loaded
      });
    } else if (data.type === "hes:close") {
      close();
    }
  });

  document.body.append(launcher, frame);
  if (options.question) document.body.append(chip);
  return { open, close };
}

declare global {
  interface Window {
    HackerEarthSupport?: { mount: typeof mount };
  }
}
window.HackerEarthSupport = { mount };
export {};

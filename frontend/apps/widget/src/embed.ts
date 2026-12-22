// embed.js: the host page's loader. It adds the "Help" launcher and the widget iframe, and
// hands the widget session tokens on request; the token never sits in a URL or in storage.
//
//   <script type="module" src="https://support.example/embed.js"></script>
//   <script>
//     HackerEarthSupport.mount({
//       widgetUrl: "https://support.example/widget.html",
//       apiBase: "https://api.support.example",
//       getToken: async () => (await fetch("/session/support-token")).text(),
//       supportUrl: "https://www.hackerearth.com/support/",   // optional
//     });
//   </script>

type MountOptions = {
  widgetUrl: string;
  apiBase: string;
  getToken: (refresh: boolean) => Promise<string>;
  supportUrl?: string;
  label?: string;
};

const STYLE = `
.hes-launcher{position:fixed;right:24px;bottom:24px;z-index:2147483000;display:inline-flex;align-items:center;gap:8px;
  min-height:48px;padding:0 20px;border:0;border-radius:100px;background:#020109;color:#fff;cursor:pointer;
  font:500 15px/1 "Geist Variable","Geist",system-ui,sans-serif;box-shadow:0 8px 24px rgba(2,1,9,.18);transition:transform .12s ease}
.hes-launcher:hover{transform:translateY(-2px)}.hes-launcher:active{transform:translateY(0)}
.hes-launcher:focus-visible{outline:none;box-shadow:0 0 0 2px #fff,0 0 0 4px #13255d}
.hes-launcher[aria-expanded="true"]{display:none}
.hes-frame{position:fixed;right:24px;bottom:24px;z-index:2147483001;width:400px;height:min(680px,calc(100dvh - 48px));
  border:1px solid rgba(2,1,9,.1);border-radius:20px;background:#fbf9f3;box-shadow:0 24px 64px rgba(2,1,9,.18);
  opacity:0;transform:translateY(8px);pointer-events:none;transition:opacity .16s ease,transform .16s ease}
.hes-frame[data-open="true"]{opacity:1;transform:none;pointer-events:auto}
@media (max-width:520px){.hes-frame{inset:0;width:100%;height:100dvh;border:0;border-radius:0}}
@media (prefers-reduced-motion:reduce){.hes-launcher,.hes-frame{transition:none}}`;

function mount(options: MountOptions): { open: () => void; close: () => void } {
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
    '<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linejoin="round" aria-hidden="true"><path d="M4 5h16v11H9l-5 4V5Z"/></svg>';
  launcher.append(document.createTextNode(options.label ?? "Help"));

  const frame = document.createElement("iframe");
  frame.id = "hes-frame";
  frame.className = "hes-frame";
  frame.title = "HE Support AI";
  frame.src = widget.href;
  frame.setAttribute("data-open", "false");
  frame.setAttribute("allow", "clipboard-write");
  frame.setAttribute("sandbox", "allow-scripts allow-same-origin allow-forms allow-popups allow-popups-to-escape-sandbox");

  const open = () => {
    frame.setAttribute("data-open", "true");
    launcher.setAttribute("aria-expanded", "true");
    frame.focus();
    frame.contentWindow?.postMessage({ type: "hes:opened" }, widget.origin);
  };
  const close = () => {
    frame.setAttribute("data-open", "false");
    launcher.setAttribute("aria-expanded", "false");
    launcher.focus();
  };
  launcher.addEventListener("click", open);

  window.addEventListener("message", async (event) => {
    if (event.origin !== widget.origin || event.source !== frame.contentWindow) return;
    const data = event.data as { type?: string; id?: string; refresh?: boolean };
    const reply = (message: Record<string, unknown>) => frame.contentWindow?.postMessage(message, widget.origin);
    if (data.type === "hes:ready") {
      reply({
        type: "hes:config",
        apiBase: options.apiBase,
        supportUrl: options.supportUrl ?? null,
        open: frame.getAttribute("data-open") === "true", // opened before the frame had loaded
      });
    } else if (data.type === "hes:token-request" && data.id) {
      try {
        reply({ type: "hes:token", id: data.id, token: await options.getToken(Boolean(data.refresh)) });
      } catch {
        // no token: the widget times out and shows its sign-in error
      }
    } else if (data.type === "hes:close") {
      close();
    }
  });

  document.body.append(launcher, frame);
  return { open, close };
}

declare global {
  interface Window {
    HackerEarthSupport?: { mount: typeof mount };
  }
}
window.HackerEarthSupport = { mount };
export {};

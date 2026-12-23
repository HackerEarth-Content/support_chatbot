import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import "@support/brand/tokens.css";
import "./widget.css";
import { App } from "./App";
import { createBridge } from "./bridge";

const bridge = createBridge();
const root = createRoot(document.getElementById("root")!);

if (!bridge.embedded) {
  root.render(
    <p className="widget-unavailable">Open support from the Ask AI button on a HackerEarth page.</p>,
  );
} else {
  bridge.ready();
  void bridge.config.then(({ apiBase, supportUrl, open, ask }) =>
    root.render(
      <StrictMode>
        <App bridge={bridge} apiBase={apiBase} supportUrl={supportUrl} openAtStart={open} askAtStart={ask} />
      </StrictMode>,
    ),
  );
}

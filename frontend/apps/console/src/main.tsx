import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import "@support/brand/tokens.css";
import "./console.css";
import { App } from "./App";

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <App />
  </StrictMode>,
);

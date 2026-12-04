import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { App } from "./App";
import "./styles.css";

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <App />
  </StrictMode>,
);

// Offline support when served over https as a standalone site (not inside a preview frame).
if ("serviceWorker" in navigator && location.protocol === "https:" && window.top === window.self && import.meta.env.PROD) {
  navigator.serviceWorker.register("./sw.js").catch(() => {});
}

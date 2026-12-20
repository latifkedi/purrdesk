import "@fontsource-variable/geist/wght.css";
import "./design/base.css";
import "./design/components.css";
import "./design/layout.css";
import "./design/views.css";
import "./design/katman.css";
import "./design/murekkep.css";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { App } from "./app/App";
import { startSpotlight } from "./lib/spotlight";

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <App />
  </StrictMode>,
);

startSpotlight();

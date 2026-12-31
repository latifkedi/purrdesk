import "@fontsource-variable/geist/wght.css";
import "@fontsource-variable/geist-mono/wght.css";
import "./design/base.css";
import "./design/components.css";
import "./design/layout.css";
import "./design/views.css";
import "./design/katman.css";
import "./design/murekkep.css";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { App } from "./app/App";
// Görünüm dosyalarının kendi CSS'inden (home.css, tanisma.css…) sonra gelmeli: son söz ince katmanın.
import "./design/ince.css";
import "./design/sohbet.css";
import "./design/derinlik.css";
import "./design/kontrast.css";
import { startSpotlight } from "./lib/spotlight";
import { applyDocumentLang } from "./lib/dil";
import { insideTauri, syncShellLang } from "./lib/daemon";
import { startGlobalHotkey } from "./lib/globalHotkey";

void syncShellLang(applyDocumentLang());

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <App />
  </StrictMode>,
);

startSpotlight();
if (insideTauri()) startGlobalHotkey();

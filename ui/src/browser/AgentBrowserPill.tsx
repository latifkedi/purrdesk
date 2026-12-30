// Üst çubuk: ajan tarayıcıyı kullanırken (ya da durdurulmuşken) sayfası ekranda değilse burada görünür ve durdurulur.
import { Bot, Pause, Play } from "lucide-react";
import { agentTabOnScreen, pauseAgentBrowser, resumeAgentBrowser, selectBrowserTab } from "../app/actions";
import { Icon } from "../components/ui";
import { t } from "../lib/dil";
import { useStore } from "../lib/store";
import { TR } from "../metin/tr";
import "./agentPill.css";

export function AgentBrowserPill() {
  const paused = useStore((s) => s.browserAgentPaused);
  const pageId = useStore((s) => s.browserAgentActivity?.pageId ?? s.browserAgentSession?.pageId ?? null);
  // Bakılan ekran ya da sekme değişince yeniden hesaplanır.
  const onScreen = useStore((s) => (s.browserPages.length > 0 && agentTabOnScreen(s.browserAgentPaused ? null : pageId)));
  if (onScreen || (!paused && !pageId)) return null;
  const stop = paused ? TR.tarayici.ajanKontrolDevam : t("Ajanı tarayıcıda durdur", "Stop the agent in the browser");
  return (
    <span className="agent-browser-pill" role="status" data-testid="agent-browser-pill">
      <button type="button" className="limit-pill" disabled={!pageId} onClick={() => { if (pageId) selectBrowserTab(pageId); }}
        title={paused ? TR.tarayici.ajanKontrolDurdu : t("Ajanın kullandığı sayfaya git", "Go to the page the agent is using")}>
        <Icon as={Bot} size={14} />
        <span>{paused ? t("Tarayıcıda durduruldu", "Stopped in browser") : t("Ajan tarayıcıda", "Agent in browser")}</span>
      </button>
      <button type="button" className="icon-btn" aria-label={stop} title={stop} onClick={paused ? resumeAgentBrowser : pauseAgentBrowser}>
        <Icon as={paused ? Play : Pause} size={14} />
      </button>
    </span>
  );
}

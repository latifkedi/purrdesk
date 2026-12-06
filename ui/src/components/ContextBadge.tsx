// P27 (Ö11): Claude oturumunun bağlam doluluğu. %70+ uyarı tonu, %85+ belirgin; okunamıyorsa hiç görünmez.
import type { Agent } from "../lib/protocol.gen";
import { contextLevel, contextText } from "../lib/p27";

export function ContextBadge({ agent }: { agent: Pick<Agent, "context_pct" | "context_approx"> | null | undefined }) {
  const text = contextText(agent);
  const level = contextLevel(agent?.context_pct);
  if (!text || !level) return null;
  return (
    <span className="ctx-badge meta mono" data-level={level}
      title={`Bağlam doluluğu ${text}${agent?.context_approx ? " (pencere bilinmiyor, 200k varsayıldı)" : ""}`}>
      {text}
    </span>
  );
}

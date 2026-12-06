// Paket B + W1-C: haber görünümü. Başlık düz metin (HTML yok); bağlantı yalnız http/https ve dış tarayıcıda açılır (openExternalUrl).
// Kart (Paneller sayfası) tüm kategorilerden en yeni birkaç başlığı özetler; kendi sayfasında sekme (kategori) başına tam liste.
import { openExternalUrl } from "../../../lib/daemon";
import { formatNewsTime, parseNews } from "../../../lib/panelData";
import type { NewsItem } from "../../../lib/panelData";
import type { DataPanel } from "../../../lib/protocol.gen";
import { useNow } from "../../../lib/useNow";

const SUMMARY = 6;

/** Kategoriler arası tekrar eden bağlantı bir kez; yeni → eski (zamansız sona). */
export function latestNews(items: NewsItem[], limit: number): NewsItem[] {
  const seen = new Set<string>();
  const sorted = [...items].sort((a, b) => (Date.parse(b.publishedAt) || 0) - (Date.parse(a.publishedAt) || 0));
  return sorted.filter((n) => (seen.has(n.url) ? false : (seen.add(n.url), true))).slice(0, limit);
}

export function HaberView({ panel, stale, cat, limit }: { panel: DataPanel; stale: boolean; cat?: string; limit?: number }) {
  const now = useNow();
  const { items: all, sources } = parseNews(panel.data);
  const scoped = cat ? all.filter((n) => n.cat === cat) : all;
  const items = cat ? scoped.slice(0, limit ?? scoped.length) : latestNews(scoped, limit ?? SUMMARY);
  const watched = cat ? sources.filter((s) => s.cat === cat) : sources;
  const down = watched.filter((s) => !s.ok);
  return (
    <div className="haber" data-stale={stale}>
      {items.length === 0 ? (
        <span className="meta faint">
          {down.length > 0 && down.length === watched.length ? "Bu sekmenin kaynaklarına ulaşılamadı" : "Başlık yok"}
        </span>
      ) : (
        <ul className="haber-list" aria-label="Haber başlıkları">
          {items.map((n, i) => {
            const time = formatNewsTime(n.publishedAt, now);
            return (
              <li key={`${i}-${n.url}`} data-stale={n.stale}>
                <button type="button" className="btn haber-item" data-variant="ghost" title={n.title}
                  onClick={() => void openExternalUrl(n.url)}>
                  <span className="haber-title">{n.title}</span>
                  <span className="meta faint haber-meta">{[n.source, time, n.stale ? "bayat" : ""].filter(Boolean).join(" · ")}</span>
                </button>
              </li>
            );
          })}
        </ul>
      )}
      {down.length > 0 && (
        <span className="meta faint haber-down" title={down.map((s) => `${s.name}${s.error ? `: ${s.error}` : ""}`).join("\n")}>
          Ulaşılamayan kaynak: {[...new Set(down.map((s) => s.name))].join(", ")}
        </span>
      )}
    </div>
  );
}

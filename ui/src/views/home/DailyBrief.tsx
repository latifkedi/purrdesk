import { openBrowserUrl } from "../../app/actions";
import { isSafeHttpUrl } from "../../lib/daemon";
import type { DailyBrief as DailyBriefModel } from "../../lib/protocol.gen";
import { useStore } from "../../lib/store";
import { useNow } from "../../lib/useNow";

export function isBriefStale(brief: DailyBriefModel, nowMs: number): boolean {
  if (brief.stale) return true;
  const exp = Date.parse(brief.expires_at);
  if (!Number.isFinite(exp) || nowMs >= exp) return true;
  if (brief.markets.length > 0 && brief.markets.every((m) => m.stale)) return true;
  return false;
}

export function formatBriefTime(iso: string): string {
  const ms = Date.parse(iso);
  if (!Number.isFinite(ms)) return "";
  return new Intl.DateTimeFormat("tr-TR", { hour: "2-digit", minute: "2-digit", hour12: false }).format(new Date(ms));
}

export function formatMarketValue(value: number): string {
  if (!Number.isFinite(value) || value <= 0) return "—";
  const digits = value >= 1000 ? 0 : 2;
  return new Intl.NumberFormat("tr-TR", {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  }).format(value);
}

export function formatChangePct(pct: number): string {
  if (!Number.isFinite(pct)) return "%0,00";
  const sign = pct > 0 ? "+" : pct < 0 ? "-" : "";
  const abs = new Intl.NumberFormat("tr-TR", {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  }).format(Math.abs(pct));
  return `${sign}%${abs}`;
}

export function DailyBrief() {
  const brief = useStore((s) => s.dailyBrief);
  const now = useNow();

  if (!brief) return null;

  const stale = isBriefStale(brief, now);
  const timeLabel = formatBriefTime(brief.generated_at);

  return (
    <section className="group daily-brief" data-stale={stale} aria-label="Günlük bakış">
      <div className="group-head">
        <h2 className="section-label">Günlük bakış</h2>
        <span className="meta faint" data-testid="daily-brief-time">
          {timeLabel ? `Üretim ${timeLabel}` : "Üretim saati yok"}
        </span>
        {stale && (
          <span className="stale-tag" data-testid="daily-brief-stale">
            bayat
          </span>
        )}
      </div>
      <div className="box daily-brief-box">
        <div className="daily-brief-markets" role="list" aria-label="Piyasalar">
          {brief.markets.slice(0, 4).map((m) => {
            const itemStale = m.stale || stale;
            const tone = m.change_pct > 0 ? "up" : m.change_pct < 0 ? "down" : "flat";
            return (
              <div
                key={m.key}
                className="daily-brief-market"
                role="listitem"
                data-stale={itemStale}
                data-tone={tone}
              >
                <span className="meta faint">{m.label}</span>
                <span className="daily-brief-val mono">
                  {m.stale && m.value <= 0 ? "—" : formatMarketValue(m.value)}
                </span>
                <span className="daily-brief-chg mono">
                  {m.stale && m.value <= 0 ? "bayat" : formatChangePct(m.change_pct)}
                </span>
              </div>
            );
          })}
        </div>
        {brief.news.length === 0 ? (
          <span className="meta faint">Haber başlığı yok</span>
        ) : (
          <ul className="daily-brief-news" aria-label="Haber başlıkları">
            {brief.news.slice(0, 3).map((item, idx) => {
              const safe = isSafeHttpUrl(item.url);
              return (
                <li key={`${idx}-${item.url}`}>
                  <button
                    type="button"
                    className="btn daily-brief-headline"
                    data-variant="ghost"
                    disabled={!safe}
                    onClick={() => {
                      if (safe) openBrowserUrl(item.url);
                    }}
                    title={item.title}
                  >
                    <span className="daily-brief-title">{item.title}</span>
                    <span className="meta faint daily-brief-source">{item.source}</span>
                  </button>
                </li>
              );
            })}
          </ul>
        )}
      </div>
    </section>
  );
}

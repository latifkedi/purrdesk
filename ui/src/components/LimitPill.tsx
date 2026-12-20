// P26: üst çubuk limit göstergesi. Hesap başı veri varsa varsayılan Claude hesabının değeri + üzerine gelince/tıklanınca
// tüm hesapların listesi (ad, e-posta, 5s, hafta, sıfırlanma, verinin yaşı). Hesap verisi yoksa eski tek hesap ölçümü.
import { useEffect, useRef, useState } from "react";
import { clockText, usageAge } from "../lib/accounts";
import { formatPct } from "../lib/format";
import { accountsWithUsage, limitSummary } from "../lib/limitView";
import { lastErrorText, poolCell, usageCells } from "../lib/quota";
import { QuotaValue } from "./QuotaValue";
import { KotaSeridi } from "./KotaSeridi";
import { yerelOzet, useYerelKullanim } from "../lib/kotaSeridi";
import { kotaCopy } from "../metin/kota";
import { TR } from "../metin/tr";
import type { AccountSummary } from "../lib/protocol.gen";
import { useStore } from "../lib/store";
import { useNow } from "../lib/useNow";
import { t } from "../lib/dil";

export { accountsWithUsage };

/** Hesap başı limit tablosu: üst çubuk açılır kutusu ve Limit sayfası aynı tabloyu kullanır. */
export function AccountLimitTable({ list, mainId, now }: { list: readonly AccountSummary[]; mainId: string | null; now: number }) {
  return (
    <table className="limit-table">
      <thead>
        <tr><th>Hesap</th><th>5 saat</th><th>Hafta</th><th>Veri</th></tr>
      </thead>
      <tbody>
        {list.map((a) => (
          <tr key={a.id} data-main={a.id === mainId || undefined} data-stale={a.usage?.stale || undefined}>
            <td>
              <span className="limit-acc">{a.label}</span>
              {a.email && <span className="meta faint limit-email">{a.email}</span>}
            </td>
            {a.usage ? (
              <>
                <td><QuotaValue cell={usageCells(a.usage).five} />
                  {a.usage.five_hour_resets_at != null && <span className="meta faint"> · {clockText(a.usage.five_hour_resets_at, now)}</span>}</td>
                <td><QuotaValue cell={usageCells(a.usage).week} />
                  {a.usage.weekly_resets_at != null && <span className="meta faint"> · {clockText(a.usage.weekly_resets_at, now)}</span>}</td>
                <td className="meta">{usageAge(a.usage, now)}{a.usage.stale ? " · eski" : ""}</td>
              </>
            ) : (
              <td colSpan={3} className="meta faint">veri yok{a.tool !== "claude" ? t(" (bu araç kullanım bildirmiyor)", " (this tool does not report usage)") : ""}</td>
            )}
          </tr>
        ))}
      </tbody>
    </table>
  );
}

export function LimitPill() {
  useYerelKullanim();
  const copy = kotaCopy();
  const accounts = useStore((s) => s.accounts);
  const selected = useStore((s) => s.selectedAccounts);
  const limit = useStore((s) => s.limit);
  const quota = useStore((s) => s.quota);
  const go = useStore((s) => s.go);
  const now = useNow();
  const [open, setOpen] = useState(false);
  const wrap = useRef<HTMLDivElement>(null);
  const hoverTimer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);

  useEffect(() => {
    if (!open) return;
    const away = (e: PointerEvent) => { if (!wrap.current?.contains(e.target as Node)) setOpen(false); };
    const esc = (e: KeyboardEvent) => { if (e.key === "Escape") setOpen(false); };
    document.addEventListener("pointerdown", away);
    document.addEventListener("keydown", esc);
    return () => { document.removeEventListener("pointerdown", away); document.removeEventListener("keydown", esc); };
  }, [open]);
  useEffect(() => () => clearTimeout(hoverTimer.current), []);

  const sum = limitSummary(accounts, selected, limit, now);
  const local = yerelOzet(quota);
  if (sum.source === "none" && !local) {
    return (
      <div className="limit-wrap">
        <button
          type="button"
          className="limit-pill"
          data-empty="true"
          onClick={() => go("panel", { panelId: "limit" })}
          aria-label={t("Limit durumu: Claude ölçümü yok. Limit sayfasını açmak için tıkla", "Limit status: no Claude measurement. Click to open the Limits page")}
          title={t("Limit durumu (ölçüm yok) · Limit sayfasını aç", "Limit status (no measurement) · open the Limits page")}
        >
          <span>Limit</span>
          <span className="meta faint">{TR.kota.veriYok}</span>
        </button>
      </div>
    );
  }
  const { who, stale, time } = sum;
  const cells = { five: sum.five, week: sum.week };
  const list = accountsWithUsage(accounts);

  return (
    <div className="limit-wrap" ref={wrap}
      onMouseEnter={() => { clearTimeout(hoverTimer.current); hoverTimer.current = setTimeout(() => setOpen(true), 250); }}
      onMouseLeave={() => { clearTimeout(hoverTimer.current); hoverTimer.current = setTimeout(() => setOpen(false), 300); }}>
      <button type="button" className="limit-pill" data-stale={stale} aria-haspopup="dialog" aria-expanded={open}
        onClick={() => setOpen(!open)}
        aria-label={`Limit durumu${who ? ` (${who})` : ""}: 5 saat ${cells.five.text}${cells.five.label ? ` (${cells.five.label})` : ""}, hafta ${cells.week.text}${cells.week.label ? ` (${cells.week.label})` : ""}, ölçüm ${time}${stale ? t(", eski ölçüm", ", old measurement") : ""}. Tüm hesaplar için tıkla`}>
        {who && <span className="meta">{who}</span>}
        <span>5s <QuotaValue cell={cells.five} /></span>
        <span className="meta faint">·</span>
        <span>Hft <QuotaValue cell={cells.week} /></span>
        <span className="meta mono">{time}</span>
        {stale && <span className="limit-stale">{t("eski ölçüm", "old measurement")}</span>}
        {local && (
          <span className="meta limit-local" data-testid="limit-yerel-ozet" title={copy.yerelAciklama}>
            {local.costText ? `${copy.toplamMaliyet(local.costText)} (${copy.kesinlik.estimated})` : copy.maliyetBilinmiyor}
          </span>
        )}
      </button>
      {open && (
        <div className="limit-pop" role="dialog" aria-label={t("Hesap limitleri", "Account limits")}>
          <KotaSeridi />
          {list.length === 0 ? (
            <span className="meta">Hesap başına veri yok; yalnız tek ölçüm var (5s {formatPct(sum.fivePct)}, Hft {formatPct(sum.weekPct)}).</span>
          ) : (
            <AccountLimitTable list={list} mainId={sum.mainId} now={now} />
          )}
          <div className="meta quota-extra" data-testid="quota-extra">
            <span>{TR.kota.agyBaslik}: {TR.kota.agyHata} <b className={quota?.antigravity_last_error_at == null ? "quota-unknown" : "mono"}>{lastErrorText(quota?.antigravity_last_error_at)}</b></span>
            <span>{TR.kota.havuzBaslik}{quota?.pool?.label ? ` (${quota.pool.label})` : ""}: <QuotaValue cell={poolCell(quota?.pool)} /></span>
          </div>
          <span className="meta faint">{t("Sıfırlanma saatleri yerel saat. Veri hesabın Claude oturumu açıkken tazelenir.", "Reset times are local time. Data refreshes while the account's Claude session is open.")}</span>
          <button type="button" className="btn" data-variant="ghost" onClick={() => { setOpen(false); go("panel", { panelId: "limit" }); }}>
            Limit panelini aç
          </button>
        </div>
      )}
    </div>
  );
}

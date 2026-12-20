// Limit sayfası (24.11 paket D): üst çubukla aynı kaynaktan (lib/limitView). Claude hesapları, Antigravity ve ücretsiz
// API havuzu ayrı bölümlerde. Kaynağı olmayan değer "bilinmiyor" yazılır ve nedeni söylenir; sayı uydurulmaz.
import { accountsForTool, clockText, usageAge } from "../../lib/accounts";
import { readLimitView } from "../../lib/agents";
import { formatPct } from "../../lib/format";
import { agyStatusText, apiAccounts, maskedKey, poolStatusText, spendText, USAGE_LIMITATION, PROVIDER_LABEL } from "../../lib/apiAccounts";
import { accountsWithUsage, limitSummary } from "../../lib/limitView";
import { lastErrorText, poolCell, type QuotaCell } from "../../lib/quota";
import { useStore } from "../../lib/store";
import { useNow } from "../../lib/useNow";
import { AccountLimitTable } from "../../components/LimitPill";
import { KotaSeridi } from "../../components/KotaSeridi";
import { QuotaValue } from "../../components/QuotaValue";
import { TR } from "../../metin/tr";
import { kotaCopy } from "../../metin/kota";
import { useYerelKullanim } from "../../lib/kotaSeridi";
import { Meter } from "../home/Home";
import { t } from "../../lib/dil";

const SOURCE_TEXT = {
  accounts: t("Hesap başı ölçüm (Claude durum satırı ya da hesabın kullanım önbelleği)", "Per-account measurement (Claude status line or the account's usage cache)"),
  file: "Vault ölçümü (.runtime/limit.json, tek hesap)",
  none: t("Ölçüm yok", "No measurement"),
} as const;

function agoText(ms: number | null | undefined, now: number): string {
  return ms == null ? "" : usageAge({ measured_at: ms, stale: false }, now);
}

function Figure({ label, cell, pct, reset }: { label: string; cell: QuotaCell; pct: number | null; reset?: string }) {
  return (
    <div className="limit-figure">
      <span className="meta">{label}</span>
      <span className="limit-figure-value"><QuotaValue cell={cell} /></span>
      <Meter value={pct} />
      <span className="meta faint">{reset ? `Sıfırlanma ${reset}` : t("Sıfırlanma saati yok", "No reset time")}</span>
    </div>
  );
}

function SectionHead({ title, note }: { title: string; note?: string }) {
  return (
    <div className="group-head">
      <h2 className="section-title">{title}</h2>
      {note && <span className="meta faint">{note}</span>}
    </div>
  );
}

export function LimitPage() {
  useYerelKullanim();
  const copy = kotaCopy();
  const accounts = useStore((s) => s.accounts);
  const selected = useStore((s) => s.selectedAccounts);
  const limit = useStore((s) => s.limit);
  const quota = useStore((s) => s.quota);
  const now = useNow();
  const sum = limitSummary(accounts, selected, limit, now);
  const main = accounts.find((a) => a.id === sum.mainId);
  const claudeList = accountsWithUsage(accounts).filter((a) => a.tool === "claude");
  const agy = accountsForTool(accounts, "agy");
  const opencode = accountsForTool(accounts, "opencode");
  const file = readLimitView(limit, now);
  const pool = quota?.pool ?? null;
  const agyErr = quota?.antigravity_last_error_at ?? null;
  const agyInfo = agyStatusText(quota?.antigravity, now);
  const api = apiAccounts(accounts);

  return (
    <div className="limit-page">
      <section className="group" aria-label={copy.seritBaslik}>
        <SectionHead title={copy.seritBaslik} note={copy.yerelAciklama} />
        <div className="box" data-testid="limit-birlesik-serit">
          <KotaSeridi bosGoster />
        </div>
      </section>

      <section className="group" aria-label="Claude">
        <SectionHead title="Claude"
          note={sum.source === "none" ? t("Ölçüm yok", "No measurement") : `${sum.who ? `${sum.who} · ` : ""}ölçüm ${sum.time}${sum.measuredAt != null ? ` (${agoText(sum.measuredAt, now)})` : ""}`} />
        {sum.source === "none" ? (
          <div className="box empty-box">
            <p className="empty-title">{t("Henüz limit ölçümü yok", "No limit measurement yet")}</p>
            <p className="meta">Bir Claude oturumu açıldığında durum satırı yüzdeleri buraya yollar. Vault'taki
              .runtime/limit.json da okunur; ikisi de yoksa değer uydurulmaz.</p>
          </div>
        ) : (
          <>
            <div className="box limit-figures" data-stale={sum.stale}>
              <Figure label={t("Beş saatlik", "5-hour")} cell={sum.five} pct={sum.fivePct}
                reset={clockText(main?.usage?.five_hour_resets_at, now) || undefined} />
              <Figure label={t("Haftalık", "Weekly")} cell={sum.week} pct={sum.weekPct}
                reset={clockText(main?.usage?.weekly_resets_at, now) || undefined} />
            </div>
            <span className="meta faint">
              Kaynak: {SOURCE_TEXT[sum.source]}
              {sum.stale && <span className="stale-tag"> · ölçüm 30 dakikadan eski, güncel olmayabilir</span>}
            </span>
            {sum.accountsStale && <span className="meta faint" data-testid="limit-hesap-eski">{TR.kota.hesapOnbellekEski}</span>}
          </>
        )}
        {claudeList.length > 0 && (
          <div className="box limit-table-box">
            <AccountLimitTable list={claudeList} mainId={sum.mainId} now={now} />
          </div>
        )}
        {sum.source === "accounts" && file.visible && (
          <span className="meta faint" data-testid="limit-file-line">
            Vault ölçümü (limit.json): 5s {formatPct(file.fiveHourPct)}, hafta {formatPct(file.weeklyPct)}, saat {file.timeText}
            {file.stale ? " · eski" : ""}
          </span>
        )}
      </section>

      <section className="group" aria-label="Antigravity">
        <SectionHead title="Antigravity (Gemini)" note={agy.length > 0 ? `${agy.length} hesap` : undefined} />
        <div className="box limit-kv">
          <div className="limit-kv-row">
            <span className="meta">{t("Kota durumu", "Quota status")}</span>
            <b className={agyInfo.tone === "bad" ? "error-text" : agyInfo.tone === "ok" ? "mono" : "quota-unknown"}
              data-testid="agy-durum">{agyInfo.headline}</b>
          </div>
          <div className="limit-kv-row">
            <span className="meta">{t("Kullanım yüzdesi", "Usage percent")}</span>
            <QuotaValue cell={{ text: TR.kota.bilinmiyor, label: null, unknown: true }} title={TR.kota.agyYuzdeYok} />
          </div>
          <div className="limit-kv-row">
            <span className="meta">{t("Son kota hatası", "Last quota error")}</span>
            <b className={agyErr == null ? "quota-unknown" : "mono"}>
              {agyErr == null ? "kayıt yok" : `${lastErrorText(agyErr)} (${agoText(agyErr, now)})`}
            </b>
          </div>
          <p className="meta faint limit-note" data-testid="agy-aciklama">{agyInfo.detail}</p>
          <p className="meta faint limit-note">Kaynak: Antigravity CLI günlüğü (~/.gemini/antigravity-cli/log, salt okuma; yalnız sunucunun
            "kota doldu" iletisi okunur). {TR.kota.agyYuzdeYok}; hesaplar: {agy.length > 0 ? agy.map((a) => a.label).join(", ") : "tanımlı değil"}.</p>
        </div>
      </section>

      <section className="group" aria-label={TR.kota.opencodeBaslik}>
        <SectionHead title={TR.kota.opencodeBaslik} note={opencode.length > 0 ? `${opencode.length} hesap` : undefined} />
        <div className="box limit-kv" data-testid="opencode-limit">
          <div className="limit-kv-row">
            <span className="meta">{t("Kullanım yüzdesi", "Usage percent")}</span>
            <QuotaValue cell={{ text: TR.kota.bilinmiyor, label: null, unknown: true }} title={TR.kota.opencodeYuzdeYok} />
          </div>
          <p className="meta faint limit-note">
            {TR.kota.opencodeYuzdeYok}; değer uydurulmaz. OpenCode oturumları şimdilik yalnız terminalde izlenir
            (canlı ajan olayı yok). Hesaplar: {opencode.length > 0 ? opencode.map((a) => a.label).join(", ") : "tanımlı değil"}.
          </p>
        </div>
      </section>

      <section className="group" aria-label={t("Ücretsiz API havuzu", "Free API pool")}>
        <SectionHead title={TR.kota.havuzBaslik} note={pool?.label ?? undefined} />
        <div className="box limit-kv">
          <div className="limit-kv-row">
            <span className="meta">{t("Kullanım", "Usage")}</span>
            <QuotaValue cell={poolCell(pool)} />
          </div>
          {pool && <Meter value={pool.pct} />}
          <div className="limit-kv-row">
            <span className="meta">{t("Ölçüm", "Measurement")}</span>
            <span className={pool?.measured_at == null ? "quota-unknown" : "mono"}>
              {pool == null ? "bilinmiyor" : pool.measured_at == null ? "zaman bilinmiyor" : `${clockText(pool.measured_at, now)} (${agoText(pool.measured_at, now)})`}
            </span>
          </div>
          <p className="meta faint limit-note" data-testid="havuz-durum">{quota?.pool_status ? poolStatusText(quota.pool_status, now)
            : pool ? t("Yerel havuz dosyasından okunuyor.", "Read from the local pool file.")
              : quota?.pool_configured ? t("Havuz kaynağı tanımlı ama dosya yok, okunamadı ya da erişilemeyen klasörde.", "A pool source is set, but the file is missing, unreadable or in a folder that cannot be reached.")
                : t("Kaynak tanımlı değil. Havuzun kullanımını yazan yerel bir JSON dosyası bağlanınca burada görünür.", "No source set. It shows up here once a local JSON file with the pool's usage is connected.")}
          </p>
          <details className="limit-details">
            <summary>{t("Yapılandırma ayrıntısı", "Configuration details")}</summary>
            <p className="mono">
              masa.local.toml [quota] pool_file (JSON dosyası) ya da pool_url (yalnız http://127.0.0.1:port/yol) · beklenen alanlar:
              {" {used_pct, updated, label}"} (kapalı klasörler hariç)
            </p>
          </details>
        </div>
      </section>

      <section className="group" aria-label={t("API anahtarları", "API keys")}>
        <SectionHead title={t("Kendi API anahtarların", "Your own API keys")} note={api.length > 0 ? `${api.length} hesap` : undefined} />
        {api.length === 0 ? (
          <div className="box empty-box">
            <p className="empty-title">{t("API anahtarı eklenmemiş", "No API key added")}</p>
            <p className="meta">Ayarlar &gt; Hesaplar bölümünden kendi LLM anahtarını ekleyebilirsin.</p>
          </div>
        ) : (
          <div className="box limit-kv">
            {api.map((a) => (
              <div className="limit-kv-row" key={a.id} data-testid={`limit-api-${a.id}`}>
                <span className="meta">{a.label} · {PROVIDER_LABEL[a.api.provider]} · <span className="mono">{maskedKey(a.api)}</span></span>
                <b className={a.api.budget_state === "over" ? "error-text" : "mono"}>
                  {spendText(a.api)}{a.api.paused ? " · duraklatıldı" : ""}
                </b>
                {a.api.budget_pct != null && <Meter value={Math.min(100, a.api.budget_pct)} />}
              </div>
            ))}
          </div>
        )}
        <span className="meta faint">{USAGE_LIMITATION}</span>
      </section>
    </div>
  );
}

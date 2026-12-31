// Limit sayfası (24.11 paket D): üst çubukla aynı kaynaktan (lib/limitView). Claude hesapları, Antigravity ve ücretsiz
// API havuzu tek listede, sağlayıcı başına bir blok (v5; kutu içinde kutu yok). Kaynağı olmayan değer "bilinmiyor" yazılır ve nedeni söylenir; sayı uydurulmaz.
import { accountsForTool, clockText, usageAge } from "../../lib/accounts";
import { readLimitView } from "../../lib/agents";
import { formatPct } from "../../lib/format";
import { agyStatusText, apiAccounts, maskedKey, poolStatusText, spendText, USAGE_LIMITATION, PROVIDER_LABEL } from "../../lib/apiAccounts";
import { accountsWithUsage, limitSummary } from "../../lib/limitView";
import { lastErrorText, poolCell } from "../../lib/quota";
import { useStore } from "../../lib/store";
import { useNow } from "../../lib/useNow";
import { AccountLimitTable } from "../../components/LimitPill";
import { KotaSeridi } from "../../components/KotaSeridi";
import { QuotaValue } from "../../components/QuotaValue";
import { TR } from "../../metin/tr";
import { kotaCopy } from "../../metin/kota";
import { useYerelKullanim } from "../../lib/kotaSeridi";
import { Meter } from "../home/Home";
import { t, uiLang } from "../../lib/dil";

const SOURCE_TEXT = {
  accounts: t("Hesap başı ölçüm (Claude durum satırı ya da hesabın kullanım önbelleği)", "Per-account measurement (Claude status line or the account's usage cache)"),
  file: t("Vault ölçümü (.runtime/limit.json, tek hesap)", "Vault measurement (.runtime/limit.json, single account)"),
  none: t("Ölçüm yok", "No measurement"),
} as const;

function agoText(ms: number | null | undefined, now: number): string {
  return ms == null ? "" : usageAge({ measured_at: ms, stale: false }, now);
}

export function LimitPage() {
  useYerelKullanim();
  const copy = kotaCopy(uiLang());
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

  const hesapSayisi = (n: number) => (n > 0 ? `${n} ${t("hesap", "accounts")}` : undefined);
  const sifirlanma = (ts: number | null | undefined) => {
    const saat = sum.source === "accounts" ? clockText(ts, now) : "";
    return saat ? t(`sıfırlanma ${saat}`, `resets ${saat}`) : undefined;
  };

  const claude = (
    <>
      {sum.source === "none" ? (
        <>
          <p className="empty-title">{t("Henüz limit ölçümü yok", "No limit measurement yet")}</p>
          <p className="meta limit-note">{t("Bir Claude oturumu açıldığında durum satırı yüzdeleri buraya yollar. Vault'taki .runtime/limit.json da okunur; ikisi de yoksa değer uydurulmaz.", "When a Claude session opens, its status line sends the percentages here. The vault's .runtime/limit.json is read too; if neither exists, no value is made up.")}</p>
        </>
      ) : (
        <>
          <span className="meta faint">
            {SOURCE_TEXT[sum.source]}
            {sum.stale && <span className="stale-tag"> · {t("ölçüm 30 dakikadan eski, güncel olmayabilir", "measured over 30 minutes ago, may be out of date")}</span>}
          </span>
          {sum.ownerUnknown && <span className="meta faint">{t("Bu dosyaya bütün Claude hesapların yazar; ölçüm başka hesabın olabilir.", "All your Claude accounts write to this file; the measurement may belong to another account.")}</span>}
          {sum.accountsStale && <span className="meta faint" data-testid="limit-hesap-eski">{TR.kota.hesapOnbellekEski}</span>}
        </>
      )}
      {/* Tek hesabın değerleri zaten satırlarda; tablo yalnız karşılaştıracak hesap varsa ya da satırlar başka kaynaktansa. */}
      {(claudeList.length > 1 || (claudeList.length === 1 && sum.source !== "accounts")) && (
        <div className="limit-table-box">
          <AccountLimitTable list={claudeList} mainId={sum.mainId} now={now} />
        </div>
      )}
      {sum.source === "accounts" && file.visible && (
        <span className="meta faint" data-testid="limit-file-line">
          {t("Vault ölçümü (limit.json): 5s", "Vault measurement (limit.json): 5h")} {formatPct(file.fiveHourPct)}, {t("hafta", "week")} {formatPct(file.weeklyPct)}, {t("saat", "at")} {file.timeText}
          {file.stale ? t(" · eski", " · stale") : ""}
        </span>
      )}
    </>
  );

  const antigravity = (
    <>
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
          {agyErr == null ? t("kayıt yok", "no records") : `${lastErrorText(agyErr)} (${agoText(agyErr, now)})`}
        </b>
      </div>
      <p className="meta faint limit-note" data-testid="agy-aciklama">{agyInfo.detail}</p>
      <details className="limit-details">
        <summary>{t("Kaynak ve hesaplar", "Source and accounts")}</summary>
        <p>{t("Kaynak: Antigravity CLI günlüğü (~/.gemini/antigravity-cli/log, salt okuma; yalnız sunucunun \"kota doldu\" iletisi okunur).", "Source: Antigravity CLI log (~/.gemini/antigravity-cli/log, read-only; only the server's \"quota reached\" message is read).")}{" "}
          {TR.kota.agyYuzdeYok}; {t("hesaplar", "accounts")}: {agy.length > 0 ? agy.map((a) => a.label).join(", ") : t("tanımlı değil", "not set")}.</p>
      </details>
    </>
  );

  const opencodeEk = (
    <div className="limit-kv" data-testid="opencode-limit">
      <div className="limit-kv-row">
        <span className="meta">{t("Kullanım yüzdesi", "Usage percent")}</span>
        <QuotaValue cell={{ text: TR.kota.bilinmiyor, label: null, unknown: true }} title={TR.kota.opencodeYuzdeYok} />
      </div>
      <p className="meta faint limit-note">
        {TR.kota.opencodeYuzdeYok}; {t("değer uydurulmaz. OpenCode oturumları şimdilik yalnız terminalde izlenir (canlı ajan olayı yok). Hesaplar:", "no value is made up. OpenCode sessions are only followed in the terminal for now (no live agent events). Accounts:")}{" "}
        {opencode.length > 0 ? opencode.map((a) => a.label).join(", ") : t("tanımlı değil", "not set")}.
      </p>
    </div>
  );

  const havuz = (
    <>
      {!pool && (
        <div className="limit-kv-row">
          <span className="meta">{t("Kullanım", "Usage")}</span>
          <QuotaValue cell={poolCell(pool)} />
        </div>
      )}
      <div className="limit-kv-row">
        <span className="meta">{t("Ölçüm", "Measurement")}</span>
        <span className={pool?.measured_at == null ? "quota-unknown" : "mono"}>
          {pool == null ? copy.bilinmiyor : pool.measured_at == null ? t("zaman bilinmiyor", "time unknown") : `${clockText(pool.measured_at, now)} (${agoText(pool.measured_at, now)})`}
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
          {t("masa.local.toml [quota] pool_file (JSON dosyası) ya da pool_url (yalnız http://127.0.0.1:port/yol) · beklenen alanlar:", "masa.local.toml [quota] pool_file (JSON file) or pool_url (only http://127.0.0.1:port/path) · expected fields:")}
          {" {used_pct, updated, label}"} {t("(kapalı klasörler hariç)", "(closed folders excluded)")}
        </p>
      </details>
    </>
  );

  const anahtarlar = (
    <>
      {api.length === 0 && (
        <>
          <p className="empty-title">{t("API anahtarı eklenmemiş", "No API key added")}</p>
          <p className="meta limit-note">{t("Ayarlar > Ajanlar ve hesaplar bölümünden kendi LLM anahtarını ekleyebilirsin.", "You can add your own LLM key in Settings > Agents and accounts.")}</p>
        </>
      )}
      {api.map((a) => (
        <div className="limit-api" key={a.id} data-testid={`limit-api-${a.id}`}>
          <div className="limit-kv-row">
            <span className="meta">{a.label} · {PROVIDER_LABEL[a.api.provider]} · <span className="mono">{maskedKey(a.api)}</span></span>
            <b className={a.api.budget_state === "over" ? "error-text" : "mono"}>
              {spendText(a.api)}{a.api.paused ? t(" · duraklatıldı", " · paused") : ""}
            </b>
          </div>
          {a.api.budget_pct != null && <Meter value={Math.min(100, a.api.budget_pct)} />}
        </div>
      ))}
      <span className="meta faint limit-note">{USAGE_LIMITATION}</span>
    </>
  );

  return (
    <section className="limit-page" aria-label={copy.seritBaslik} data-testid="limit-birlesik-serit">
      <KotaSeridi bosGoster
        sonlar={{ "claude-5h": sifirlanma(main?.usage?.five_hour_resets_at), "claude-7d": sifirlanma(main?.usage?.weekly_resets_at) }}
        ek={{
          claude: {
            baslik: "Claude",
            not: sum.source === "none" ? undefined
              : `${sum.who ? `${sum.who} · ` : ""}${t("ölçüm", "measured")} ${sum.time}${sum.measuredAt != null ? ` (${agoText(sum.measuredAt, now)})` : ""}`,
            icerik: claude,
          },
          opencode: { baslik: TR.kota.opencodeBaslik, not: hesapSayisi(opencode.length), icerik: opencodeEk },
          antigravity: { baslik: "Antigravity (Gemini)", not: hesapSayisi(agy.length), icerik: antigravity, satirsiz: true },
          havuz: { baslik: TR.kota.havuzBaslik, not: pool?.label ?? undefined, icerik: havuz },
          api: { baslik: t("Kendi API anahtarların", "Your own API keys"), not: hesapSayisi(api.length), icerik: anahtarlar, satirsiz: true },
        }} />
      <p className="meta faint limit-note">{copy.yerelAciklama}</p>
    </section>
  );
}

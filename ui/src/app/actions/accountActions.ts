// AI hesap yönetimi ve otomatik hesap geçişi eylemleri (P20/P23/P26).
import { client } from "../connection";
import { limitResetAt, loginProfileFor, nextAccountForTerminal, PROJECT_ACCOUNTS_KEY, readProjectAccounts, withoutProjectAccount } from "../../lib/accounts";
import type { AccountTool, NextAccountOpts, TerminalTool } from "../../lib/accounts";
import type { AccountSwitch, Terminal } from "../../lib/protocol.gen";
import { useStore } from "../../lib/store";
import { notifyActionError } from "./errorNotice";
import { bilgi } from "../../lib/bildirim";
import { commitLayout, liveLayout, openTerminal } from "./terminalActions";
import { t } from "../../lib/dil";
import { setSetting } from "./sessionActions";

/**
 * Limit dolan terminali aynı klasörde sıradaki uygun hesapla sürdürür (P26: daemon `terminal.continue`
 * oturum dosyasını hedef hesaba kopyalayıp `claude --resume` açar; olmazsa devir mesajıyla yeni oturum).
 */
/** Limiti dolan terminal → işi sürdüren terminal. */
const successors = new Map<string, string>();

/** İş öteki hesaptaki terminalde sürüyor mu: aynı oturum ikinci kez geçirilmesin diye öneri gizlenir. */
export function continuesElsewhere(terminalId: string, terminals: readonly Pick<Terminal, "id" | "status">[]): boolean {
  loadHandled();
  const next = successors.get(terminalId);
  return next !== undefined && terminals.some((x) => x.id === next && x.status === "running");
}

export async function continueWithNextAccount(
  terminalId: string,
  opts?: { stay?: boolean; exclude?: readonly string[] },
): Promise<Terminal | null> {
  const s = useStore.getState();
  const term = s.terminals.find((t) => t.id === terminalId);
  if (!term) return null;
  const pick: NextAccountOpts = { sw: s.accountSwitch, exclude: opts?.exclude };
  const nextAcc = nextAccountForTerminal(term, s.accounts, pick);
  if (!nextAcc) return null;
  const t = await client.request("terminal.continue", { id: term.id, account_id: nextAcc.id });
  successors.set(term.id, t.id);
  saveHandled();
  useStore.getState().pushEvent("terminal.opened", t);
  commitLayout(liveLayout());
  if (opts?.stay) useStore.getState().set({ terminalId: t.id });
  else useStore.getState().go("terminals", { terminalId: t.id });
  return t;
}

/** P26: otomatik geçiş zinciri — yeni terminal, kaynağın denediği hesapları devralır (döngü koruması). */
const switchChain = new Map<string, string[]>();
/** Otomatik geçişte bırakılan hesap -> dolan penceresinin sıfırlanma saati: o saat geçince zincirde olsa da yeniden denenir. */
const freeAgainAt = new Map<string, number>();
const RESET_GRACE_MS = 60_000;
const autoHandled = new Set<string>();
/** Aynı terminal için eşzamanlı geçiş istekleri tek isteğe katılır; ikinci çağıran da sonucu alır. */
const inFlight = new Map<string, Promise<Terminal | null>>();
/** Uygun hesap yokken yalnız bir kez bildirim; hesap boşalınca geçiş yeniden denenir. */
const noAccountNoticed = new Set<string>();

// Arayüz yeniden yüklenince (daemon ve terminaller yaşarken) limiti dolu eski terminal ikinci kez geçirilmesin.
const HANDLED_KEY = "masa.autoSwitch";
const HANDLED_MAX = 200;
let handledLoaded = false;

function loadHandled(): void {
  if (handledLoaded) return;
  handledLoaded = true;
  try {
    const raw: unknown = JSON.parse(window.localStorage.getItem(HANDLED_KEY) ?? "{}");
    const { handled, chain, next, free } = (raw ?? {}) as { handled?: unknown; chain?: unknown; next?: unknown; free?: unknown };
    if (Array.isArray(handled)) for (const id of handled) if (typeof id === "string") autoHandled.add(id);
    if (Array.isArray(chain)) {
      for (const row of chain) {
        if (Array.isArray(row) && typeof row[0] === "string" && Array.isArray(row[1])) switchChain.set(row[0], row[1].map(String));
      }
    }
    if (Array.isArray(free)) {
      for (const row of free) if (Array.isArray(row) && typeof row[0] === "string" && typeof row[1] === "number") freeAgainAt.set(row[0], row[1]);
    }
    if (Array.isArray(next)) {
      for (const row of next) if (Array.isArray(row) && typeof row[0] === "string" && typeof row[1] === "string") successors.set(row[0], row[1]);
    }
  } catch {
    // depolama yok ya da bozuk: bellek içi koruma sürer
  }
}

function saveHandled(): void {
  try {
    window.localStorage.setItem(HANDLED_KEY, JSON.stringify({
      handled: [...autoHandled].slice(-HANDLED_MAX), chain: [...switchChain].slice(-HANDLED_MAX), next: [...successors].slice(-HANDLED_MAX), free: [...freeAgainAt],
    }));
  } catch {
    // depolama kapalı: bellek içi koruma sürer
  }
}

/**
 * Otomatik geçiş açıkken limit dolan terminal bir kez geçirilir: onay beklemeden sıradaki uygun hesapta
 * sürdürür. Zincirde denenmiş (sıfırlanma saati geçmedikçe), dolu ya da girişsiz hesaba geçmez; uygun yoksa yalnız bildirim.
 * Dönen: yeni terminal ya da null (geçiş yok).
 */
async function runAutoSwitch(terminalId: string, early: boolean): Promise<Terminal | null> {
  const s = useStore.getState();
  const term = s.terminals.find((t) => t.id === terminalId);
  if (!term || term.status !== "running") return null;
  const tried = (switchChain.get(terminalId) ?? []).filter((id) => id !== term.account_id && !(Date.now() >= (freeAgainAt.get(id) ?? Infinity) + RESET_GRACE_MS));
  const chain = [...tried, ...(term.account_id ? [term.account_id] : [])];
  const resetAt = limitResetAt(term, s.accounts);
  const next = () => nextAccountForTerminal(term, useStore.getState().accounts, { sw: useStore.getState().accountSwitch, exclude: chain });
  if (!next() && freeAgainAt.size > 0) await refreshAccounts(); // sıfırlanan hesabın yüzdesi listede henüz eski olabilir
  if (!next()) {
    if (noAccountNoticed.has(terminalId)) return null;
    noAccountNoticed.add(terminalId);
    useStore.getState().set({ notice: early
      ? t("Kullanım eşiği aşıldı; geçilecek uygun hesap yok, oturum bu hesapta sürüyor.", "Usage threshold passed; no account to switch to, so the session stays on this one.")
      : t("Limit doldu; otomatik geçilecek uygun hesap yok (tümü dolu, denenmiş ya da girişsiz).", "Limit reached; no account left to switch to (all full, tried or signed out).") });
    return null;
  }
  try {
    const opened = await continueWithNextAccount(terminalId, { stay: s.view !== "terminals", exclude: chain });
    if (!opened) return null;
    // Koruma yalnız gerçekten geçiş yapıldıktan sonra kalıcı olur: hata sonrası yeniden denenebilir.
    autoHandled.add(terminalId);
    switchChain.set(opened.id, chain);
    if (term.account_id) {
      if (resetAt === null) freeAgainAt.delete(term.account_id); else freeAgainAt.set(term.account_id, resetAt);
    }
    saveHandled();
    const label = opened.account_label;
    useStore.getState().set({ notice: bilgi(early
      ? t(`Kullanım eşiği aşıldı; ${label ?? "sıradaki hesap"} ile otomatik devam edildi.`, `Usage threshold passed; continued automatically with ${label ?? "the next account"}.`)
      : t(`Limit doldu; ${label ?? "sıradaki hesap"} ile otomatik devam edildi.`, `Limit reached; continued automatically with ${label ?? "the next account"}.`)) });
    return opened;
  } catch (e) {
    notifyActionError(e, t("Otomatik hesap geçişi başarısız", "Automatic account switch failed"));
    return null;
  }
}

export function autoSwitchTerminal(terminalId: string, early = false): Promise<Terminal | null> {
  loadHandled();
  if (autoHandled.has(terminalId)) return Promise.resolve(null);
  const running = inFlight.get(terminalId);
  if (running) return running;
  const p = runAutoSwitch(terminalId, early).finally(() => {
    if (inFlight.get(terminalId) === p) inFlight.delete(terminalId);
  });
  inFlight.set(terminalId, p);
  return p;
}

/** Testler için zincir durumunu sıfırlar. */
export function resetAutoSwitchState(): void {
  switchChain.clear();
  freeAgainAt.clear();
  successors.clear();
  autoHandled.clear();
  inFlight.clear();
  noAccountNoticed.clear();
  handledLoaded = false;
}

export async function setAccountSwitch(next: AccountSwitch): Promise<void> {
  const res = await client.request("account.set_switch", next);
  useStore.setState({ accounts: res.accounts, accountSwitch: res.switch ?? next });
}

/**
 * Arayüzden yeni AI hesabı ekler (P20): daemon dizini hazırlar ve masa.local.toml'a yazar; ardından o hesabın
 * ortamıyla giriş terminali açılır (Claude ilk açılışta giriş ister). Daemon'u yeniden başlatmak gerekmez.
 */
export async function addAccount(tool: TerminalTool, label: string): Promise<Terminal> {
  const res = await client.request("account.add", { tool, label: label.trim() || null });
  useStore.setState({ accounts: res.accounts });
  // P23: junction kurulamayıp kopyaya düştüyse üst çubukta uyarı (sayfa giriş terminaline geçer)
  if (res.warnings && res.warnings.length > 0) useStore.getState().set({ notice: res.warnings.join(" ") });
  return openTerminal(res.login_profile, { kind: "chief" }, { accountId: res.account_id });
}

/** P23: hesap listesini (giriş durumu dahil) daemon'dan tazeler; hata sessizce yoksayılır. */
export async function refreshAccounts(): Promise<void> {
  try {
    const res = await client.request("account.list", {});
    if (Array.isArray(res?.accounts)) useStore.setState({ accounts: res.accounts });
  } catch {
    // eski daemon ya da bağlantı yok: anlık görüntüdeki liste kalır
  }
}

export async function renameAccount(id: string, label: string): Promise<void> {
  const res = await client.request("account.rename", { id, label: label.trim() });
  useStore.setState({ accounts: res.accounts });
}

/** Yalnız TOML bloğu kalkar; hesap dizini ve o hesapla açık terminaller yerinde kalır. */
export async function removeAccount(id: string): Promise<void> {
  const res = await client.request("account.remove", { id });
  useStore.setState((s) => {
    const selected = Object.fromEntries(Object.entries(s.selectedAccounts).filter(([, v]) => v !== id));
    return { accounts: res.accounts, selectedAccounts: selected };
  });
  const map = readProjectAccounts(useStore.getState().settings);
  const next = withoutProjectAccount(map, id);
  if (JSON.stringify(next) !== JSON.stringify(map)) await setSetting(PROJECT_ACCOUNTS_KEY, next).catch(() => undefined);
}

/** Kalıcı varsayılan; oturumdaki seçim de buna çekilir ki başlatma hemen yeni varsayılanla açılsın. */
export async function setDefaultAccount(id: string, tool: AccountTool): Promise<void> {
  const res = await client.request("account.set_default", { id });
  useStore.setState((s) => ({ accounts: res.accounts, selectedAccounts: { ...s.selectedAccounts, [tool]: id } }));
}

/** Giriş gereken hesap için giriş terminali (P20'deki ekleme akışıyla aynı). */
export async function loginAccount(id: string, tool: AccountTool): Promise<Terminal> {
  return openTerminal(loginProfileFor(tool, useStore.getState().profiles), { kind: "chief" }, { accountId: id });
}

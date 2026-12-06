// AI hesap yönetimi ve otomatik hesap geçişi eylemleri (P20/P23/P26).
import { client } from "../connection";
import { loginProfileFor, nextAccountForTerminal } from "../../lib/accounts";
import type { AccountTool, NextAccountOpts, TerminalTool } from "../../lib/accounts";
import type { AccountSwitch, Terminal } from "../../lib/protocol.gen";
import { useStore } from "../../lib/store";
import { notifyActionError } from "./errorNotice";
import { commitLayout, liveLayout, openTerminal } from "./terminalActions";

/**
 * Limit dolan terminali aynı klasörde sıradaki uygun hesapla sürdürür (P26: daemon `terminal.continue`
 * oturum dosyasını hedef hesaba kopyalayıp `claude --resume` açar; olmazsa devir mesajıyla yeni oturum).
 */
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
  useStore.getState().pushEvent("terminal.opened", t);
  commitLayout(liveLayout());
  if (opts?.stay) useStore.getState().set({ terminalId: t.id });
  else useStore.getState().go("terminals", { terminalId: t.id });
  return t;
}

/** P26: otomatik geçiş zinciri — yeni terminal, kaynağın denediği hesapları devralır (döngü koruması). */
const switchChain = new Map<string, string[]>();
const autoHandled = new Set<string>();

/**
 * Otomatik geçiş açıkken limit dolan terminal için bir kez çağrılır: onay beklemeden sıradaki uygun hesapta
 * sürdürür. Zincirde denenmiş, dolu ya da girişsiz hesaba geçmez; uygun yoksa yalnız bildirim.
 * Dönen: yeni terminal ya da null (geçiş yok).
 */
export async function autoSwitchTerminal(terminalId: string): Promise<Terminal | null> {
  if (autoHandled.has(terminalId)) return null;
  autoHandled.add(terminalId);
  const s = useStore.getState();
  const term = s.terminals.find((t) => t.id === terminalId);
  if (!term || term.status !== "running") return null;
  const chain = [...(switchChain.get(terminalId) ?? []), ...(term.account_id ? [term.account_id] : [])];
  try {
    const opened = await continueWithNextAccount(terminalId, { stay: s.view !== "terminals", exclude: chain });
    if (!opened) {
      useStore.getState().set({ notice: "Limit doldu; otomatik geçilecek uygun hesap yok (tümü dolu, denenmiş ya da girişsiz)." });
      return null;
    }
    switchChain.set(opened.id, chain);
    useStore.getState().set({ notice: `Limit doldu; ${opened.account_label ?? "sıradaki hesap"} ile otomatik devam edildi.` });
    return opened;
  } catch (e) {
    notifyActionError(e, "Otomatik hesap geçişi başarısız");
    return null;
  }
}

/** Testler için zincir durumunu sıfırlar. */
export function resetAutoSwitchState(): void {
  switchChain.clear();
  autoHandled.clear();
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

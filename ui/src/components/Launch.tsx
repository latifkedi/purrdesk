// "Ajan başlat": Claude, Antigravity, Codex, PowerShell. Varsayılan hedef şef; ikinci seçenek bir proje.
// P24: her yerde aynı düğme (LaunchButton): tek tık varsayılan hesapla başlatır; birden çok hesap varsa yanındaki ok hesap seçtirir.
// P26: terminal sayfasında tek "+ Yeni" menüsü (NewMenu); giriş gerekli hesapta düğme tek tıkla giriş açar.
import { Asterisk, Braces, ChevronDown, ChevronRight, CodeXml, Orbit, Plus, SquareTerminal } from "lucide-react";
import type { LucideIcon } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { continuesElsewhere, loginAccount, openTerminal, rememberProjectAccount } from "../app/actions";
import { boundAgent } from "../lib/agents";
import { limitResetAt, useLimitWait } from "../terminal/limitWait";
import { LimitResume } from "./LimitResume";
import type { AgentProfile } from "../app/actions";
import {
  accountsForTool, defaultAccountId, isAccountFull, nextAccountForTerminal, profileTool, showsLimit,
  profileUnavailable, rememberedAccountId,
} from "../lib/accounts";
import type { AccountSummary, ProfileSummary, Terminal } from "../lib/protocol.gen";
import { fuzzyFilter } from "../lib/fuzzy";
import { comboHint, comboOf } from "../lib/shortcuts";
import { useStore } from "../lib/store";
import { useShownError } from "../lib/useShownError";
import type { LaunchTarget } from "../lib/store";
import { TR } from "../metin/tr";
import { NextAccountButton } from "./AccountBadge";
import { TemplateChips } from "./Templates";
import { Dialog, Icon, Kbd, Segmented } from "./ui";
import { t, t as L } from "../lib/dil";

export interface AgentDef { profile: AgentProfile; label: string; icon: LucideIcon }

export const AGENTS: AgentDef[] = [
  { profile: "claude", label: "Claude", icon: Asterisk },
  { profile: "agy", label: "Antigravity", icon: Orbit },
  { profile: "codex", label: "Codex", icon: CodeXml },
  { profile: "opencode", label: "OpenCode", icon: Braces },
  { profile: "pwsh", label: "PowerShell", icon: SquareTerminal },
];

export function targetLabel(target: LaunchTarget, name?: string): string {
  return target.kind === "chief" ? t("Şef olarak", "As chief") : (name ?? t("Projede", "In the project"));
}

function useTargetName(target: LaunchTarget) {
  return useStore((s) => (target.kind === "project" ? s.projects.find((p) => p.id === target.projectId)?.name : undefined));
}

/** Hatırlanan proje artık yoksa (silindi/gizlendi) hedef şefe düşer. */
function useEffectiveTarget(): LaunchTarget {
  const stored = useStore((s) => s.launchTarget);
  const exists = useStore((s) => stored.kind === "chief" || s.projects.some((p) => p.id === stored.projectId));
  return exists ? stored : { kind: "chief" };
}

export type Launcher = ReturnType<typeof useLauncher>;

/** `shown`: hatanın yazdığı yer açık mı (menü kapalıyken ya da bileşen sökülünce hata üst çubuğa gider). */
export function useLauncher(opts?: { stay?: boolean; worktreeId?: string | null; hidden?: boolean }, shown = true) {
  const [error, setError] = useShownError(shown);
  const [busy, setBusy] = useState<AgentProfile | null>(null);
  const launch = async (profile: AgentProfile, target: LaunchTarget, accountId?: string | null): Promise<Terminal | null> => {
    setError("");
    setBusy(profile);
    try {
      return await openTerminal(profile, target, { ...opts, accountId: accountId ?? null });
    } catch (e) {
      setError((e as Error).message || t("Terminal açılamadı", "Could not open terminal"));
      return null;
    } finally {
      setBusy(null);
    }
  };
  /** Açılırken düğmeler kilitlenir (çift tık ikinci giriş terminali açmaz); açılamazsa false. */
  const login = async (acc: AccountSummary, profile: AgentProfile): Promise<boolean> => {
    setError("");
    setBusy(profile);
    try {
      await loginAccount(acc.id, acc.tool);
      return true;
    } catch (e) {
      setError((e as Error).message || t("Giriş terminali açılamadı", "Could not open the sign-in terminal"));
      return false;
    } finally {
      setBusy(null);
    }
  };
  return { launch, login, error, busy };
}

/** Kısa ipucu: profil yoksa "tanımlı değil", varsa ama komut bulunamadıysa "kurulu değil"; uzun açıklama title'da kalır. */
export function unavailableShort(profile: AgentProfile, profiles: readonly ProfileSummary[]): string {
  const missing = !profiles.some((p) => p.name === profile);
  if (profile === "codex") {
    return missing
      ? t("Codex profili tanımlı değil · Purrdesk'i güncelle", "No Codex profile defined · update Purrdesk")
      : t("Codex kurulu değil · kurup Purrdesk'i yeniden başlat", "Codex is not installed · install it and restart Purrdesk");
  }
  if (profile === "opencode") {
    return missing
      ? t("OpenCode profili tanımlı değil · Purrdesk'i güncelle", "No OpenCode profile defined · update Purrdesk")
      : t("OpenCode kurulu değil · kurup Purrdesk'i yeniden başlat", "OpenCode is not installed · install it and restart Purrdesk");
  }
  return t("Komut bulunamadı", "Command not found");
}

/** Hesap menüsü satırı: ad, e-posta, giriş/dolu durumu. */
function AccountItem({ acc, chosen, onPick, itemRole = "menuitem" }: {
  acc: AccountSummary; chosen: boolean; onPick(): void; itemRole?: "menuitem" | "button";
}) {
  const sw = useStore((s) => s.accountSwitch);
  const full = isAccountFull(acc, sw);
  const state = acc.logged_in === false ? t("giriş gerekli", "sign-in required") : full ? t("limit dolu", "limit reached") : chosen ? t("varsayılan", "default") : "";
  return (
    <button type="button" role={itemRole} className="launch-menu-item" onClick={onPick}
      title={acc.logged_in === false ? t(`${acc.label}: giriş yapılmamış, tıkla giriş terminali açılsın`, `${acc.label}: not signed in, click to open a sign-in terminal`) : acc.email ?? acc.label}>
      <span className="launch-menu-main">
        <span>{acc.label}</span>
        {acc.email && <span className="meta faint launch-menu-email">{acc.email}</span>}
      </span>
      {state && <span className="meta" data-state={acc.logged_in === false ? "needed" : full ? "full" : "ok"}>{state}</span>}
    </button>
  );
}

/**
 * Tek başlatma düğmesi (ana ekran, boş terminal sayfası, proje sayfası aynı davranır).
 * Ana tık: oturum seçimi → kalıcı varsayılan → ilk hesap. Ok: hesap listesi; seçilen hesapla hemen başlatır.
 * P26: seçili hesabın girişi yoksa düğme "Giriş gerekli" der ve tıklayınca o hesabın giriş terminalini açar.
 */
export function LaunchButton({
  agent, target, launcher, variant, caption, onOpened,
}: {
  agent: AgentDef; target: LaunchTarget; launcher: Launcher; variant: "card" | "chip";
  caption?: string; onOpened?(t: Terminal): void;
}) {
  const accounts = useStore((s) => s.accounts);
  const selectedAccounts = useStore((s) => s.selectedAccounts);
  const profiles = useStore((s) => s.profiles);
  const [open, setOpen] = useState(false);
  const wrap = useRef<HTMLDivElement>(null);
  const tool = profileTool(agent.profile);
  const list = accountsForTool(accounts, tool);
  const multi = list.length > 1;
  const remembered = useStore((s) => rememberedAccountId(s.accounts, tool, target.kind === "project" ? target.projectId : null, s.settings));
  const chosenId = remembered ?? defaultAccountId(accounts, tool, selectedAccounts);
  const chosenAcc = list.find((a) => a.id === chosenId);
  const chosen = multi ? chosenAcc : undefined;
  const needsLogin = chosenAcc?.logged_in === false;
  const unavailable = profileUnavailable(profiles, agent.profile);
  const noTarget = target.kind === "project" && !target.projectId;
  const disabled = launcher.busy !== null || noTarget || unavailable !== null;
  const busy = launcher.busy === agent.profile;

  useEffect(() => {
    if (!open) return;
    const away = (e: PointerEvent) => { if (!wrap.current?.contains(e.target as Node)) setOpen(false); };
    const esc = (e: KeyboardEvent) => {
      if (e.key !== "Escape") return;
      // Önce menü kapanır; içinde durduğu "Ajan başlat" penceresi açık kalır.
      e.stopPropagation();
      e.preventDefault();
      setOpen(false);
      wrap.current?.querySelector<HTMLElement>(".launch-more")?.focus();
    };
    document.addEventListener("pointerdown", away);
    document.addEventListener("keydown", esc, true);
    return () => { document.removeEventListener("pointerdown", away); document.removeEventListener("keydown", esc, true); };
  }, [open]);

  const start = async (accountId: string | null, picked = false) => {
    setOpen(false);
    const acc = list.find((a) => a.id === accountId);
    if (acc?.logged_in === false) {
      await launcher.login(acc, agent.profile);
      return;
    }
    const t = await launcher.launch(agent.profile, target, accountId);
    if (t && picked && accountId) rememberProjectAccount(agent.profile, target, accountId);
    if (t) onOpened?.(t);
  };
  const where = caption ?? "";
  const accountText = chosen ? chosen.label : "";
  const title = unavailable
    ?? (needsLogin ? t(`${chosenAcc?.label ?? "Hesap"}: giriş yapılmamış · tıkla, giriş terminali açılsın`, `${chosenAcc?.label ?? "Account"}: not signed in · click to open a sign-in terminal`)
      : [agent.label, accountText, chosen?.email ?? "", where].filter(Boolean).join(" · "));
  const metaText = busy ? t("Açılıyor", "Opening") : unavailable ? unavailableShort(agent.profile, profiles)
    : needsLogin ? t("Giriş gerekli", "Sign-in required") : [accountText, where].filter(Boolean).join(" · ");

  const main = variant === "card" ? (
    <button type="button" className="launch-btn" disabled={disabled} title={title} data-login={needsLogin || undefined}
      onClick={() => void start(chosenId)}>
      <Icon as={agent.icon} size={18} />
      <span className="launch-text">
        <span className="launch-name">{agent.label}</span>
        <span className="meta">{metaText}</span>
      </span>
    </button>
  ) : (
    <button type="button" className="btn" disabled={disabled} title={title} data-login={needsLogin || undefined}
      onClick={() => void start(chosenId)}>
      <Icon as={agent.icon} size={14} />
      {busy ? t("Açılıyor", "Opening") : agent.label}
      {!busy && needsLogin ? <span className="faint"> · {t("giriş gerekli", "sign-in required")}</span>
        : !busy && accountText ? <span className="faint"> · {accountText}</span> : null}
    </button>
  );

  return (
    <div className="launch-split" data-variant={variant} data-multi={multi} ref={wrap}
      onBlur={(e) => { if (open && !wrap.current?.contains(e.relatedTarget as Node | null)) setOpen(false); }}>
      {main}
      {multi && (
        <button type="button" className="launch-more" disabled={disabled} aria-haspopup="menu" aria-expanded={open}
          aria-label={t(`${agent.label} hesabı seç`, `Choose ${agent.label} account`)} title={t(`${agent.label} hesabı seç`, `Choose ${agent.label} account`)} onClick={() => setOpen(!open)}>
          <Icon as={ChevronDown} size={14} />
        </button>
      )}
      {open && multi && (
        <div className="launch-menu" role="menu" aria-label={t(`${agent.label} hesabı`, `${agent.label} account`)}>
          {list.map((acc) => (
            <AccountItem key={acc.id} acc={acc} chosen={acc.id === chosenId} onPick={() => void start(acc.id, true)} />
          ))}
        </div>
      )}
    </div>
  );
}

/** Hedef seçici: tek açılır kutu (Şef + projeler). */
function TargetSelect({ target }: { target: LaunchTarget }) {
  const projects = useStore((s) => s.projects);
  const set = useStore((s) => s.set);
  return (
    <select className="select" aria-label={t("Başlatma hedefi", "Launch target")} value={target.kind === "chief" ? "" : target.projectId}
      onChange={(e) => set({ launchTarget: e.target.value ? { kind: "project", projectId: e.target.value } : { kind: "chief" } })}>
      <option value="">{t("Şef olarak", "As chief")}</option>
      {projects.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
    </select>
  );
}

/**
 * Büyük hâl (boş terminal sayfası, proje sayfası): hedef seçici + dört kart. `fixed` verilirse hedef sabittir.
 * `row`: ana ekranda tek satır (hedef kutusu + dört küçük düğme).
 */
export function LaunchPanel({
  fixed, row = false, stay, worktreeId = null, onOpened,
}: {
  fixed?: LaunchTarget; row?: boolean; stay?: boolean; worktreeId?: string | null; onOpened?(t: Terminal): void;
}) {
  const stored = useEffectiveTarget();
  const projects = useStore((s) => s.projects);
  const accounts = useStore((s) => s.accounts);
  const accountSwitch = useStore((s) => s.accountSwitch);
  const terminals = useStore((s) => s.terminals);
  const agents = useStore((s) => s.agents);
  const set = useStore((s) => s.set);
  const target = fixed ?? stored;
  const name = useTargetName(target);
  const [hidden, setHidden] = useState(false);
  const launcher = useLauncher({ stay, worktreeId, hidden });
  const choose = (k: "chief" | "project") =>
    set({ launchTarget: k === "chief" ? { kind: "chief" } : { kind: "project", projectId: projects[0]?.id ?? "" } });

  const limitWaits = useLimitWait((s) => s.waits);
  const limitedTerminal = terminals.find((t) => {
    const bound = boundAgent(agents, t.id);
    return !continuesElsewhere(t.id, terminals) && showsLimit(t, bound, accounts)
      && (nextAccountForTerminal(t, accounts, { sw: accountSwitch }) !== null || (t.status === "running" && (limitWaits[t.id] !== undefined || limitResetAt(t, accounts) !== null)));
  });
  const limitedLabel = limitedTerminal
    ? accounts.find((a) => a.id === limitedTerminal.account_id)?.label ?? limitedTerminal.account_label
    : null;

  return (
    <div className="launch" data-row={row}>
      {!fixed && (row ? <TargetSelect target={target} /> : (
        <div className="launch-target">
          <Segmented label={t("Başlatma hedefi", "Launch target")} value={target.kind}
            options={[{ id: "chief", label: t("Şef olarak", "As chief") }, { id: "project", label: t("Bir projede aç", "Open in a project") }]} onChange={choose} />
          {target.kind === "project" && (
            <select className="select" aria-label={t("Proje seç", "Choose project")} value={target.projectId}
              onChange={(e) => set({ launchTarget: { kind: "project", projectId: e.target.value } })}>
              {projects.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
            </select>
          )}
        </div>
      ))}
      <div className="launch-buttons">
        {AGENTS.map((a) => (
          <LaunchButton key={a.profile} agent={a} target={target} launcher={launcher} variant={row ? "chip" : "card"}
            caption={row ? undefined : targetLabel(target, name)} onOpened={onOpened} />
        ))}
      </div>
      <label className="launch-secret meta" title={TR.gizli.baslatmaIpucu}>
        <input type="checkbox" checked={hidden} onChange={(e) => setHidden(e.target.checked)} />
        {TR.gizli.baslatma}
      </label>
      <div className="launch-templates">
        <TemplateChips target={target} stay={stay} onOpened={onOpened} compact={row} worktreeId={worktreeId} hidden={hidden} />
      </div>
      {limitedTerminal && (
        <div className="limit-switch-bar" role="region" aria-label={t("Limit geçişi", "Limit switch")}>
          <span className="meta">
            <strong>{limitedTerminal.title}</strong>
            {limitedLabel ? ` (${limitedLabel})` : ""} {L("limit doldu", "limit reached")}
          </span>
          <NextAccountButton
            terminal={limitedTerminal}
            agent={boundAgent(agents, limitedTerminal.id)}
            stay={stay}
          />
          {limitedTerminal.status === "running" && <LimitResume terminal={limitedTerminal} />}
        </div>
      )}
      {launcher.error && <span className="meta error-text" role="alert">{launcher.error}</span>}
    </div>
  );
}

/**
 * P26: terminal sayfasının tek "+ Yeni" menüsü. Nereye (aramalı Şef/proje listesi) + dört ajan; çok hesaplı
 * araçta ok ile hesap alt listesi. Ctrl+Shift+T açar (launchOpen), Esc kapatır ve odağı düğmeye döndürür.
 */
export function NewMenu() {
  const open = useStore((s) => s.launchOpen);
  const set = useStore((s) => s.set);
  const target = useEffectiveTarget();
  const projects = useStore((s) => s.projects);
  const accounts = useStore((s) => s.accounts);
  const selectedAccounts = useStore((s) => s.selectedAccounts);
  const profiles = useStore((s) => s.profiles);
  const settings = useStore((s) => s.settings);
  const [hidden, setHidden] = useState(false);
  const launcher = useLauncher({ hidden }, open);
  const [query, setQuery] = useState("");
  const [expanded, setExpanded] = useState<string | null>(null);
  const wrap = useRef<HTMLDivElement>(null);
  const name = useTargetName(target);
  const close = (refocus = false) => {
    set({ launchOpen: false });
    setQuery("");
    setExpanded(null);
    setHidden(false);
    if (refocus) wrap.current?.querySelector<HTMLElement>(".new-btn")?.focus();
  };

  useEffect(() => {
    if (!open) return;
    const timer = setTimeout(() => {
      wrap.current?.querySelector<HTMLInputElement>(".new-search")?.focus();
    }, 0);
    const away = (e: PointerEvent) => { if (!wrap.current?.contains(e.target as Node)) close(); };
    const esc = (e: KeyboardEvent) => { if (e.key === "Escape") { e.stopPropagation(); close(true); } };
    document.addEventListener("pointerdown", away);
    document.addEventListener("keydown", esc);
    return () => {
      clearTimeout(timer);
      document.removeEventListener("pointerdown", away);
      document.removeEventListener("keydown", esc);
    };
    // close yalnız store ve yerel durum yazar; her çizimde yeniden bağlamaya gerek yok
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);

  const places = useMemo(() => {
    const all = [{ id: "", name: t("Şef", "Chief") }, ...projects.map((p) => ({ id: p.id, name: p.name }))];
    const q = query.trim();
    return q ? fuzzyFilter(all, q, (x) => x.name) : all;
  }, [projects, query]);

  /** Yukarı/aşağı ok: menüdeki etkin düğmeler ve arama kutusu arasında dolaşır (başa/sona sarar). */
  const arrowNav = (e: React.KeyboardEvent<HTMLElement>) => {
    if (e.key !== "ArrowDown" && e.key !== "ArrowUp") return;
    const items = [...e.currentTarget.querySelectorAll<HTMLElement>("input, button:not(:disabled)")];
    if (items.length === 0) return;
    e.preventDefault();
    const i = items.indexOf(document.activeElement as HTMLElement);
    const next = e.key === "ArrowDown" ? (i + 1) % items.length : (i <= 0 ? items.length - 1 : i - 1);
    items[next].focus();
  };

  const pickPlace = (id: string) => set({ launchTarget: id ? { kind: "project", projectId: id } : { kind: "chief" } });
  const start = async (agent: AgentDef, acc: AccountSummary | undefined, picked = false) => {
    if (acc?.logged_in === false) {
      if (await launcher.login(acc, agent.profile)) close(); // hata menüde görünür: önce kapanırsa kaybolur
      return;
    }
    const t = await launcher.launch(agent.profile, target, acc?.id ?? null);
    if (t && picked && acc) rememberProjectAccount(agent.profile, target, acc.id);
    if (t) close();
  };

  return (
    <div className="new-menu" ref={wrap}>
      <button type="button" className="btn new-btn" data-variant="default" aria-haspopup="dialog" aria-expanded={open}
        title={`${L("Yeni terminal", "New terminal")}${comboHint("terminal.new")}`} onClick={() => (open ? close() : set({ launchOpen: true }))}>
        <Icon as={Plus} size={14} />{t("Yeni", "New")}<Icon as={ChevronDown} size={12} />
      </button>
      {open && (
        <div className="new-pop" role="dialog" aria-label={t("Yeni terminal", "New terminal")} onKeyDown={arrowNav}>
          <div className="new-section">
            <span className="section-label">{t("Nereye", "Where")} · <b>{targetLabel(target, name)}</b></span>
            <input className="input new-search" autoFocus aria-label={t("Hedef ara", "Search targets")} placeholder={t("Şef ya da proje ara", "Search chiefs or projects")} value={query}
              onChange={(e) => setQuery(e.target.value)}
              onKeyDown={(e) => { if (e.key === "Enter" && places[0]) { e.preventDefault(); pickPlace(places[0].id); } }} />
            <div className="new-places" role="radiogroup" aria-label={t("Hedefler", "Targets")}>
              {places.slice(0, 8).map((pl) => {
                const on = (target.kind === "chief" && !pl.id) || (target.kind === "project" && target.projectId === pl.id);
                return (
                  <button key={pl.id || "chief"} type="button" role="radio" aria-checked={on} className="new-place"
                    onClick={() => pickPlace(pl.id)}>{pl.name}</button>
                );
              })}
              {places.length === 0 && <span className="meta faint">{t("Eşleşen yok", "No matches")}</span>}
            </div>
          </div>
          <div className="new-section">
            <div className="new-section-head">
              <span className="section-label">{t("Ajan", "Agent")}</span>
              <label className="launch-secret meta" title={TR.gizli.baslatmaIpucu}>
                <input type="checkbox" checked={hidden} onChange={(e) => setHidden(e.target.checked)} />
                {TR.gizli.baslatma}
              </label>
            </div>
            {AGENTS.map((a) => {
              const tool = profileTool(a.profile);
              const list = accountsForTool(accounts, tool);
              const chosenId = rememberedAccountId(accounts, tool, target.kind === "project" ? target.projectId : null, settings)
                ?? defaultAccountId(accounts, tool, selectedAccounts);
              const chosen = list.find((x) => x.id === chosenId);
              const unavailable = profileUnavailable(profiles, a.profile);
              const isOpen = expanded === a.profile;
              return (
                <div key={a.profile} className="new-agent">
                  <div className="new-agent-row">
                    <button type="button" className="new-agent-main" disabled={launcher.busy !== null || unavailable !== null}
                      title={unavailable ?? undefined} onClick={() => void start(a, chosen)}>
                      <Icon as={a.icon} size={16} />
                      <span>{launcher.busy === a.profile ? t("Açılıyor…", "Opening…") : a.label}</span>
                      <span className="meta faint">
                        {unavailable ? unavailableShort(a.profile, profiles)
                          : chosen?.logged_in === false ? `${chosen.label} · ${t("giriş gerekli", "sign-in required")}`
                            : list.length > 1 && chosen ? chosen.label : ""}
                      </span>
                    </button>
                    {list.length > 1 && !unavailable && (
                      <button type="button" className="btn" data-variant="ghost" aria-expanded={isOpen}
                        aria-label={t(`${a.label} hesabı seç`, `Choose ${a.label} account`)} onClick={() => setExpanded(isOpen ? null : a.profile)}>
                        <Icon as={isOpen ? ChevronDown : ChevronRight} size={14} />
                      </button>
                    )}
                  </div>
                  {isOpen && (
                    <div className="new-accounts" role="group" aria-label={t(`${a.label} hesapları`, `${a.label} accounts`)}>
                      {list.map((acc) => (
                        <AccountItem key={acc.id} acc={acc} chosen={acc.id === chosenId} itemRole="button" onPick={() => void start(a, acc, true)} />
                      ))}
                    </div>
                  )}
                </div>
              );
            })}
          </div>
          <div className="new-section new-section-templates">
            <TemplateChips target={target} hidden={hidden} compact manage={false} heading={t("Şablon", "Templates")} onOpened={() => close()} />
          </div>
          <div className="new-foot meta faint">{comboOf("terminal.new") && <><Kbd>{comboOf("terminal.new")}</Kbd> {t("açar ·", "opens ·")} </>}{t("Esc kapatır", "Esc closes")}</div>
          {launcher.error && <span className="meta error-text" role="alert">{launcher.error}</span>}
        </div>
      )}
    </div>
  );
}

/** Sol çubuk: dört yinelenen düğme yerine tek "+ Yeni" (diyaloğu ya da terminal sayfasındaki menüyü açar). */
export function SideNewButton() {
  const set = useStore((s) => s.set);
  return (
    <button type="button" className="side-btn side-new" data-tour="nav-new" title={`${L("Yeni terminal", "New terminal")}${comboHint("terminal.new")}`} aria-label={t("Yeni terminal", "New terminal")}
      onClick={() => set({ launchOpen: true })}>
      <Icon as={Plus} size={18} /><span className="side-label">{t("Yeni terminal", "New terminal")}</span>
    </button>
  );
}

/** Ctrl+Shift+T / palet: terminal sayfasında sekme varken NewMenu açılır; başka yerde bu diyalog. */
export function LaunchDialog() {
  const open = useStore((s) => s.launchOpen);
  const owner = useStore((s) => s.launchOwner);
  const menuHandles = useStore((s) => s.view === "terminals" && s.terminals.length > 0);
  const view = useStore((s) => s.view);
  const projectId = useStore((s) => s.projectId);
  // Açılışta kimin sahiplendiği store.launchOwner'da tutulur: menü açıkken son terminal kapanırsa diyalog
  // ansızın açılmaz; menü kapanmış sayılır (P26 denetim riski).
  const orphaned = open && owner === "menu" && !menuHandles;
  useEffect(() => {
    if (orphaned) useStore.getState().set({ launchOpen: false });
  }, [orphaned]);
  const show = open && (owner ?? (menuHandles ? "menu" : "dialog")) === "dialog";
  const inProject = view === "project" && projectId !== null;
  return (
    <Dialog open={show} onClose={() => useStore.getState().set({ launchOpen: false })} title={t("Ajan başlat", "Start agent")}>
      <div className="dialog-body">
        <LaunchPanel stay={inProject ? undefined : false} onOpened={() => useStore.getState().set({ launchOpen: false })} />
      </div>
    </Dialog>
  );
}

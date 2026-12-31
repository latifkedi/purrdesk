import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { RestoreCardContent } from "../components/RestoreCard";
import type { AccountSummary, Agent, RestoreOffer, Terminal } from "./protocol.gen";
import { contextLevel, contextText, mergeRestoredLayout, restoreAge, restoreCount, shouldSwitchRunning } from "./p27";
import { applyEvent, applySnapshot, emptyServerData } from "./store";

const term = (over: Partial<Terminal> = {}): Terminal => ({
  id: "t1", launch_id: "l1", profile: "claude", title: "claude", cwd: "C:\\kod", status: "running",
  started_at: 0, last_activity_at: 0, account_id: "a", ...over,
});
const agent = (over: Partial<Agent> = {}): Agent => ({
  session_id: "s1", provider: "claude", state: "your_turn", attention: false, confidence: "certain", terminal_id: "t1",
  subagents: 0, started_at: 0, updated_at: 0, ...over,
});
const acc = (pct: number | null, tool: AccountSummary["tool"] = "claude"): AccountSummary => ({
  id: "a", label: "A", tool, usage: pct == null ? null : { five_hour_pct: pct, weekly_pct: 10, stale: false },
});
const offer = (): RestoreOffer => ({
  saved_at: 1_000, clean: false, items: [
    { key: "t1", profile: "claude", title: "İş", cwd: "C:\\kod", resume: true },
    { key: "t2", profile: "pwsh", title: "pwsh", cwd: "C:\\yok", problem: "klasör silinmiş" },
  ],
});

describe("P27 bağlam göstergesi", () => {
  it("eşikler: %70 uyarı, %85 belirgin, yoksa gösterilmez", () => {
    expect(contextLevel(null)).toBeNull();
    expect(contextLevel(Number.NaN)).toBeNull();
    expect(contextLevel(69.9)).toBe("ok");
    expect(contextLevel(70)).toBe("warn");
    expect(contextLevel(85)).toBe("high");
  });
  it("pencere bilinmiyorsa '~' ile, yoksa null", () => {
    expect(contextText(agent({ context_pct: 72.4, context_approx: true }))).toBe("~%72");
    expect(contextText(agent({ context_pct: 50, context_approx: false }))).toBe("%50");
    expect(contextText(agent())).toBeNull();
    expect(contextText(undefined)).toBeNull();
  });
});

describe("P27 geri yükleme", () => {
  it("sayı yalnız açılabilenleri sayar; yaş 7 günden eskiyse işaretli", () => {
    expect(restoreCount(offer())).toBe(1);
    expect(restoreCount(null)).toBe(0);
    expect(restoreAge(0, 30_000)).toEqual({ text: "az önce", old: false });
    expect(restoreAge(0, 3 * 3600_000).text).toBe("3 sa önce");
    expect(restoreAge(0, 8 * 86400_000)).toEqual({ text: "8 gün önce", old: true });
    expect(restoreAge(5_000, 0).text).toBe("az önce"); // saat geri gitti: negatif yaş yok
  });
  it("geri yüklenen sekmeler mevcut düzenin sonuna eklenir; bozuk/çakışan atlanır", () => {
    const cur = { tabs: [{ id: "a", name: "", dir: "cols" as const, panes: ["x"], focus: "x" }] };
    const out = mergeRestoredLayout(cur, { tabs: [
      { id: "tab-r-n1", name: "İki", dir: "rows", panes: ["n1", "n2"], focus: "n2" },
      { id: "a", name: "", dir: "cols", panes: ["n3"], focus: "n3" },
      { id: "tab-r-x", name: "", dir: "cols", panes: ["x"], focus: "x" },
      "bozuk",
    ] });
    expect(out.tabs.map((t) => t.id)).toEqual(["a", "tab-r-n1"]);
    expect(out.tabs[1]).toMatchObject({ dir: "rows", panes: ["n1", "n2"], focus: "n2" });
    expect(mergeRestoredLayout(cur, null)).toEqual(cur);
  });

  it("terminaller geri gelince tarayıcı bölmesi aralarındaki eski yerine ve boyutuna döner; başka yere konduysa orada kalır", () => {
    const shape = { d: "cols", r: 0.7, a: 0, b: { d: "rows", r: 0.4, a: 0, b: 0 } } as const;
    const eski = { tabs: [{ id: "tab-r-A", name: "iş", dir: "cols", panes: ["A", "page:p1", "B"], focus: "A", shape }] };
    const alone = { tabs: [{ id: "x", name: "", dir: "cols" as const, panes: ["page:p1"], focus: "page:p1" }] };
    expect(mergeRestoredLayout(alone, eski).tabs).toEqual([expect.objectContaining({ panes: ["A", "page:p1", "B"], shape })]);
    const moved = { tabs: [{ id: "x", name: "", dir: "cols" as const, panes: ["C", "page:p1"], focus: "C" }] };
    expect(mergeRestoredLayout(moved, eski).tabs.map((t) => t.panes)).toEqual([["C", "page:p1"], ["A", "B"]]);
    expect(mergeRestoredLayout(moved, eski).tabs[1].shape).toEqual({ d: "cols", r: 0.7, a: 0, b: 0 });
  });
  it("store: snapshot önerisi ve restore.changed ile kalkması", () => {
    let s = applySnapshot(emptyServerData(), {
      projects: [], terminals: [], agents: [], tasks: [], attention: [], settings: {}, restore: offer(),
    });
    expect(s.restore?.items).toHaveLength(2);
    s = applyEvent(s, "restore.changed", { offer: null });
    expect(s.restore).toBeNull();
  });
});

describe("P27 çalışan terminali eşikte geçirme", () => {
  it("yalnız ayar açık, hesap dolu ve ajan boştayken", () => {
    expect(shouldSwitchRunning(term(), agent(), [acc(99)], null, true)).toBe(true);
    expect(shouldSwitchRunning(term(), agent(), [acc(99)], null, false)).toBe(false);
    expect(shouldSwitchRunning(term(), agent({ state: "running" }), [acc(99)], null, true)).toBe(false);
    expect(shouldSwitchRunning(term(), agent({ state: "permission" }), [acc(99)], null, true)).toBe(false);
    expect(shouldSwitchRunning(term(), undefined, [acc(99)], null, true)).toBe(false);
    expect(shouldSwitchRunning(term(), agent(), [acc(50)], null, true)).toBe(false);
    expect(shouldSwitchRunning(term(), agent(), [acc(null)], null, true)).toBe(false);
    expect(shouldSwitchRunning(term({ seal: "sent" }), agent(), [acc(99)], null, true)).toBe(false);
    expect(shouldSwitchRunning(term({ status: "exited" }), agent(), [acc(99)], null, true)).toBe(false);
    expect(shouldSwitchRunning(term(), agent(), [acc(99, "codex")], null, true)).toBe(false);
    expect(shouldSwitchRunning(term(), agent(), [acc(60)], { auto: false, threshold_pct: 50, caps: {} }, true)).toBe(true);
  });
});

describe("RestoreCard bilgi ve uyarı ayrımı", () => {
  it("yalnız bilgi notu varken 'uyarı' yerine 'bilgi' yazar, her ikisi varsa ayırır", () => {
    const infoHtml = renderToStaticMarkup(createElement(RestoreCardContent, {
      now: 10_000,
      offer: {
        saved_at: 9_000,
        clean: true,
        items: [
          {
            key: "t1",
            profile: "claude",
            title: "Claude · Şef",
            cwd: "C:\\kod",
            resume: false,
            note: "önceki konuşma kaydı bulunamadı; Claude yeni oturumla açılacak",
          },
        ],
      },
    }));
    expect(infoHtml).toContain("1 bilgi");
    expect(infoHtml).not.toContain("uyarı");

    const bothHtml = renderToStaticMarkup(createElement(RestoreCardContent, {
      now: 10_000,
      offer: {
        saved_at: 9_000,
        clean: false,
        items: [
          { key: "t1", profile: "claude", title: "Claude · Şef", cwd: "C:\\kod", resume: false, note: "yeni oturum" },
          { key: "t2", profile: "pwsh", title: "pwsh", cwd: "C:\\yok", resume: false, problem: "klasör silinmiş" },
        ],
      },
    }));
    expect(bothHtml).toContain("2 uyarı");
  });
});

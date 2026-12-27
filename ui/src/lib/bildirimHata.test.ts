import { describe, expect, it, vi } from "vitest";
import { createNotificationController, NOTIFY_COOLDOWN_MS, type DesktopNotice } from "./notify";
import type { Agent, Terminal } from "./protocol.gen";

const agent = (state: Agent["state"], over: Partial<Agent> = {}): Agent => ({
  session_id: "0123456789abcdef", provider: "claude", state, attention: true, started_at: 1, updated_at: 1,
  confidence: "certain", subagents: 0, terminal_id: "t1", ...over,
});
const term = (over: Partial<Terminal>) => ({ id: "t1", title: "GİZLİ İSTEM METNİ", title_full: "GİZLİ İSTEM METNİ", ...over }) as Terminal;

function kur() {
  const sent: DesktopNotice[] = [];
  let clock = 0;
  const ctrl = createNotificationController({ isFocused: () => false, emit: (n) => sent.push(n), now: () => clock });
  const step = (a: Agent, terminals: Terminal[] = [term({})]) =>
    ctrl.evaluate({ agents: [a], attention: [], projects: [], terminals, settings: {} });
  ctrl.seed([agent("running")], []);
  return { sent, step, ctrl, ileri: (ms: number) => { clock += ms; } };
}

describe("hata bildirimi ve bildirim metni", () => {
  it("hata ajan başına bir kez; yeniden bağlanma ve süre geçmesi tekrar ettirmez", () => {
    const { sent, step, ctrl, ileri } = kur();
    step(agent("error", { error_reason: "GİZLİ NEDEN" }));
    ileri(3_600_000);
    step(agent("running"));
    step(agent("error"));
    ctrl.reset();
    ctrl.seed([agent("running")], []);
    step(agent("error"));
    expect(sent.map((n) => n.state)).toEqual(["error"]);
  });

  it("araya tamamlanan bir tur girince sonraki hata yeniden bildirilir", () => {
    const { sent, step } = kur();
    step(agent("error"));
    step(agent("running"));
    step(agent("your_turn"));
    step(agent("running"));
    step(agent("error"));
    expect(sent.map((n) => n.state)).toEqual(["error", "error"]); // sıra sende 60 sn sınırında kaldı
  });

  it("60 sn sınırı hatayı yutmaz", () => {
    const { sent, step } = kur();
    step(agent("your_turn"));
    step(agent("error"));
    expect(sent.map((n) => n.state)).toEqual(["your_turn", "error"]);
  });

  it("60 sn içinde gelen izin isteği kaybolmaz: süre dolunca hâlâ bekliyorsa bildirilir", () => {
    vi.useFakeTimers();
    try {
      const sent: DesktopNotice[] = [];
      let focused = false;
      const ctrl = createNotificationController({ isFocused: () => focused, emit: (n) => sent.push(n) });
      const step = (a: Agent) => ctrl.evaluate({ agents: [a], attention: [], projects: [], terminals: [term({})], settings: {} });
      const states = () => sent.map((n) => n.state);
      ctrl.seed([agent("running")], []);
      step(agent("your_turn"));
      vi.advanceTimersByTime(20_000);
      step(agent("running")); // sıradaki istem gitti
      step(agent("permission"));
      expect(states()).toEqual(["your_turn"]);
      vi.advanceTimersByTime(40_000);
      expect(states()).toEqual(["your_turn", "permission"]);

      // Süre dolmadan yanıtlandı, görüldü ya da pencere önde: sonradan bildirim gelmez.
      step(agent("running"));
      step(agent("permission"));
      step(agent("tool"));
      vi.advanceTimersByTime(NOTIFY_COOLDOWN_MS);
      step(agent("your_turn"));
      step(agent("running"));
      step(agent("your_turn"));
      step(agent("your_turn", { attention: false }));
      vi.advanceTimersByTime(NOTIFY_COOLDOWN_MS);
      expect(states()).toEqual(["your_turn", "permission", "your_turn"]);
      step(agent("running"));
      step(agent("your_turn"));
      step(agent("running"));
      step(agent("permission"));
      focused = true;
      vi.advanceTimersByTime(NOTIFY_COOLDOWN_MS);
      expect(states()).toEqual(["your_turn", "permission", "your_turn", "your_turn"]);
    } finally {
      vi.useRealTimers();
    }
  });

  it("gövdede araç adı + kullanıcının verdiği ad; otomatik başlık ve hata nedeni yok", () => {
    const named = kur();
    named.step(agent("error", { error_reason: "GİZLİ NEDEN", provider: "codex" }), [term({ user_title: "  sunucu\nişi  " })]);
    expect(named.sent[0].body).toMatch(/^Codex · sunucu işi · \S/);

    const unnamed = kur();
    unnamed.step(agent("permission"));
    expect(unnamed.sent[0].body).toMatch(/· 01234567 ·/);
    expect(JSON.stringify([...named.sent, ...unnamed.sent])).not.toContain("GİZLİ");
  });
});

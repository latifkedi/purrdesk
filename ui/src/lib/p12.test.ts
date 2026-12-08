import { describe, expect, it, vi } from "vitest";
import { isExternalSession, readLimitView, sortAgents, sortAttention } from "./agents";
import { createNotificationController, NOTIFY_COOLDOWN_MS, type DesktopNotice } from "./notify";
import type { Agent, AttentionItem, Project } from "./protocol.gen";

const attn = (session_id: string, state: AttentionItem["state"], since: number, over: Partial<AttentionItem> = {}): AttentionItem => ({
  session_id, state, since, ...over,
});

const agent = (session_id: string, state: Agent["state"], updated_at = 1000, over: Partial<Agent> = {}): Agent => ({
  session_id,
  provider: "claude",
  state,
  attention: state === "permission" || state === "your_turn" || state === "error",
  started_at: 500,
  updated_at,
  confidence: "certain",
  subagents: 0,
  ...over,
});

describe("dikkat sıralaması (izin > hata > sıra sende; aynı türde en eski önce)", () => {
  it("tür önceliğini ve en eski zamanı korur", () => {
    const items = [
      attn("y2", "your_turn", 50),
      attn("y1", "your_turn", 10),
      attn("e2", "error", 40),
      attn("p2", "permission", 30),
      attn("e1", "error", 20),
      attn("p1", "permission", 5),
    ];
    expect(sortAttention(items).map((x) => x.session_id)).toEqual(["p1", "p2", "e1", "e2", "y1", "y2"]);
  });

  it("dış oturumda terminal olmadığı tespit edilir", () => {
    expect(isExternalSession({ terminal_id: null, confidence: "external" })).toBe(true);
    expect(isExternalSession({ terminal_id: "t1", confidence: "certain" })).toBe(false);
  });

  it("ajan listesi dikkat gerekenleri ve çalışanları üste koyar", () => {
    const list = [
      agent("done", "ended", 9000),
      agent("run", "running", 2000),
      agent("perm", "permission", 1000),
      agent("err", "error", 3000),
    ];
    expect(sortAgents(list).map((a) => a.session_id)).toEqual(["perm", "err", "run", "done"]);
  });
});

describe("limit göstergesi (yok/bozuk/bayat)", () => {
  const now = 1_800_000_000_000;
  it("null veya yüzdeleri boşsa gizlenir", () => {
    expect(readLimitView(null, now).visible).toBe(false);
    expect(readLimitView({ stale: true }, now).visible).toBe(false);
  });
  it("bayat veya 30 dk eskiyse stale=true döner", () => {
    expect(readLimitView({ five_hour_pct: 40, weekly_pct: 55, measured_at: now - 31 * 60_000, stale: false }, now).stale).toBe(true);
    expect(readLimitView({ five_hour_pct: 40, weekly_pct: 55, measured_at: now - 5 * 60_000, stale: true }, now).stale).toBe(true);
    expect(readLimitView({ five_hour_pct: 40, weekly_pct: 55, measured_at: now - 5 * 60_000, stale: false }, now).stale).toBe(false);
  });
});

describe("masaüstü bildirim denetleyicisi", () => {
  const projects: Project[] = [{ id: "p1", name: "Masa", workers: [] }];
  it("yalnız permission/your_turn için, odaksızken ve ayardan açıkken tetiklenir; 60 sn sınırlar", () => {
    let focused = false;
    let clock = 100_000;
    const sent: DesktopNotice[] = [];
    const ctrl = createNotificationController({
      isFocused: () => focused,
      emit: (n) => sent.push(n),
      now: () => clock,
    });

    ctrl.seed([agent("s1", "running")], []);
    // Hata veya running bildirim üretmez
    ctrl.evaluate({ agents: [agent("s1", "error")], attention: [], projects, settings: { notifications: true } });
    expect(sent).toHaveLength(0);

    // Odaktayken permission gelirse bildirim çıkmaz
    focused = true;
    ctrl.evaluate({ agents: [agent("s1", "permission")], attention: [], projects, settings: { notifications: true } });
    expect(sent).toHaveLength(0);

    // Ayardan kapalıyken odaksız olsa da çıkmaz
    focused = false;
    ctrl.evaluate({ agents: [agent("s1", "your_turn")], attention: [], projects, settings: { notifications: false } });
    expect(sent).toHaveLength(0);

    // Hızlı değişim: 60 sn içinde yalnız 1 bildirim
    ctrl.evaluate({ agents: [agent("s1", "running")], attention: [], projects, settings: { notifications: true } });
    ctrl.evaluate({ agents: [agent("s1", "permission", 1, { project_id: "p1", terminal_id: "t1" })], attention: [], projects, settings: { notifications: true } });
    expect(sent).toHaveLength(1);
    expect(sent[0]).toMatchObject({ sessionId: "s1", state: "permission", terminalId: "t1", title: "Purrdesk · Masa" });

    clock += 15_000;
    ctrl.evaluate({ agents: [agent("s1", "running")], attention: [], projects, settings: { notifications: true } });
    ctrl.evaluate({ agents: [agent("s1", "your_turn")], attention: [], projects, settings: { notifications: true } });
    expect(sent).toHaveLength(1);

    clock += NOTIFY_COOLDOWN_MS;
    ctrl.evaluate({ agents: [agent("s1", "running")], attention: [], projects, settings: { notifications: true } });
    ctrl.evaluate({ agents: [agent("s1", "your_turn")], attention: [], projects, settings: { notifications: true } });
    expect(sent).toHaveLength(2);
    expect(vi.isFakeTimers()).toBe(false);
  });
});

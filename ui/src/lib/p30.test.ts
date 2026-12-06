import { describe, expect, it } from "vitest";
import { launchParams } from "../app/actions";
import { TR } from "../metin/tr";
import type { Terminal, VaultProposal } from "./protocol.gen";
import { applyEvent, emptyServerData } from "./store";
import { applyParams, writeReducer } from "./vaultWrite";
import type { WriteState } from "./vaultWrite";

const prop = (sha = "a".repeat(64)): VaultProposal => ({
  kind: "worker.remove", path: "projeler/Alfa/Alfa.md", sha256: sha, truncated: false,
  diff: [{ op: "del", text: "- 2026-11-17 01:00 · claude · eski" }],
});

describe("P30 önerili yazma akışı", () => {
  it("öneri → onay → yazıldı", () => {
    let s: WriteState = { phase: "loading" };
    s = writeReducer(s, { type: "proposed", proposal: prop() });
    expect(s.phase).toBe("ready");
    s = writeReducer(s, { type: "apply" });
    expect(s.phase).toBe("writing");
    s = writeReducer(s, { type: "applied", result: { status: "written", sha256: "b".repeat(64) } });
    expect(s).toEqual({ phase: "done", message: TR.yazma.yazildi });
  });

  it("çift onay ikinci yazma başlatmaz; hazır olmayan öneri onaylanmaz", () => {
    const writing: WriteState = { phase: "writing", proposal: prop() };
    expect(writeReducer(writing, { type: "apply" })).toBe(writing);
    const loading: WriteState = { phase: "loading" };
    expect(writeReducer(loading, { type: "apply" })).toBe(loading);
  });

  it("çakışmada güncel fark gösterilir, yeni sha ile yeniden onaylanır", () => {
    const fresh = prop("c".repeat(64));
    const s = writeReducer({ phase: "writing", proposal: prop() },
      { type: "applied", result: { status: "conflict", sha256: fresh.sha256, proposal: fresh, message: "değişti" } });
    expect(s).toEqual({ phase: "ready", proposal: fresh, note: TR.yazma.cakisma });
    if (s.phase !== "ready") throw new Error("beklenmedik");
    expect(applyParams({ kind: "worker.remove", project_id: "p", target: "x" }, s.proposal).base_sha256).toBe(fresh.sha256);
  });

  it("çakışmada hedef satır kalmadıysa yazma düğmesi yok, mesaj var", () => {
    const s = writeReducer({ phase: "writing", proposal: prop() },
      { type: "applied", result: { status: "conflict", sha256: "d".repeat(64), proposal: null, message: "satır bulunamadı" } });
    expect(s.phase).toBe("conflict-gone");
  });

  it("değişiklik yoksa ve hata durumunda", () => {
    expect(writeReducer({ phase: "writing", proposal: prop() },
      { type: "applied", result: { status: "unchanged", sha256: "a".repeat(64) } })).toEqual({ phase: "done", message: TR.yazma.degisiklikYok });
    const e = writeReducer({ phase: "writing", proposal: prop() }, { type: "failed", message: "kilitli" });
    expect(e).toEqual({ phase: "error", message: "kilitli", proposal: prop() });
    expect(writeReducer(e, { type: "reload" })).toEqual({ phase: "loading" });
  });
});

describe("P30 gizli oturum", () => {
  it("başlatma parametresi yalnız açıkken gönderilir", () => {
    expect(launchParams("claude", { kind: "chief" }, null, null, true)).toEqual({ profile: "claude", project_id: null, hidden: true });
    expect(launchParams("claude", { kind: "chief" })).not.toHaveProperty("hidden");
  });

  it("terminal.updated gizli bayrağını taşır", () => {
    const t: Terminal = { id: "t1", launch_id: "l1", profile: "claude", title: "x", cwd: "C:\\k", status: "running",
      started_at: 0, last_activity_at: 0 };
    let d = applyEvent(emptyServerData(), "terminal.opened", t);
    d = applyEvent(d, "terminal.updated", { ...t, hidden: true });
    expect(d.terminals[0].hidden).toBe(true);
  });

  it("metinler Türkçe ve durum listesi kapalı sözcük içerir", () => {
    expect(TR.yazma.durumlar).toContain("bitti");
    expect(TR.gizli.rozet).toBe("gizli");
  });
});

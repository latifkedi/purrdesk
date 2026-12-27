// @vitest-environment jsdom
// Yeni worktree formu: istek içeriği, uzun iş, ret metni, çift gönderme, kopma.
import { createElement } from "react";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { client } from "../app/connection";
import { CREATE_POLL_MS } from "../app/actions/terminalActions";
import type { WorktreeCreateResult } from "../lib/protocol.gen";
import { useStore } from "../lib/store";
import { createRefusal, linkNotes } from "../lib/worktrees";
import { WorktreeCreateDialog } from "./WorktreeCreate";

const onCreated = vi.fn();
const onClose = vi.fn();
let answers: (WorktreeCreateResult | Error)[] = [];
const sent = () => vi.mocked(client.request).mock.calls.filter((c) => c[0] === "worktree.create").map((c) => c[1]);

beforeEach(() => {
  vi.useFakeTimers();
  vi.spyOn(client, "request").mockImplementation((async (cmd: string) => {
    if (cmd === "worktree.branches") return { project_id: "p", branches: ["master", "gelistirme"], default: "master", truncated: false };
    const a = answers.shift()!;
    if (a instanceof Error) throw a;
    return a;
  }) as never);
});
afterEach(() => { cleanup(); vi.useRealTimers(); vi.restoreAllMocks(); onCreated.mockReset(); onClose.mockReset(); });

const flush = (ms = 0) => act(async () => { await vi.advanceTimersByTimeAsync(ms); });
const open = async () => {
  render(createElement(WorktreeCreateDialog, { projectId: "p", onClose, onCreated }));
  await flush();
};
const type = (v: string) => fireEvent.change(screen.getByLabelText("Yeni dalın adı"), { target: { value: v } });
const go = () => fireEvent.click(screen.getByRole("button", { name: "Oluştur" }));

describe("WorktreeCreateDialog", () => {
  it("yalnız proje, dal ve taban yollar; ad boşken gönderilemez", async () => {
    answers = [{ state: "done", worktree_id: "w9", path: "C:\\x" }];
    await open();
    expect((screen.getByRole("button", { name: "Oluştur" }) as HTMLButtonElement).disabled).toBe(true);
    type("  özellik/arama ");
    fireEvent.change(screen.getByLabelText("Şu daldan başla"), { target: { value: "gelistirme" } });
    go();
    await flush();
    expect(sent()).toEqual([{ project_id: "p", branch: "özellik/arama", base: "gelistirme", link_deps: false, copy_env: false }]);
    expect(onCreated).toHaveBeenCalledWith("özellik/arama", "w9", { linked: [], skipped: [], copied: [], notCopied: [] });
  });

  it("bağımlılık klasörleri yalnız kutu işaretlenince istenir, sonuç bildirime taşınır", async () => {
    answers = [{ state: "done", worktree_id: "w2", linked: ["ui/node_modules"], link_skipped: [".venv"] }];
    await open();
    type("a");
    fireEvent.click(screen.getByRole("checkbox", { name: /node_modules/ }));
    go();
    await flush();
    expect(sent()).toEqual([{ project_id: "p", branch: "a", base: null, link_deps: true, copy_env: false }]);
    expect(onCreated).toHaveBeenCalledWith("a", "w2", { linked: ["ui/node_modules"], skipped: [".venv"], copied: [], notCopied: [] });
    expect(linkNotes({ linked: ["ui/node_modules"], skipped: [".venv"] })).toEqual([
      "Bağlandı: ui/node_modules.",
      "Burada npm ci çalıştırma: ana klasörün node_modules'ünü boşaltır.",
      "Bağlanmadı: .venv (ana klasörün koduna bağlı ya da bağlantı kurulamadı).",
    ]);
    expect(linkNotes({ linked: [], skipped: [] })).toEqual([]);
  });

  it(".env kopyalama ayrı kutudur; kopyalananlar ve kopyalanamayanlar yazılır", async () => {
    answers = [{ state: "done", worktree_id: "w3", copied: [".env"], copy_skipped: ["ui/.env.local"] }];
    await open();
    type("a");
    fireEvent.click(screen.getByRole("checkbox", { name: /\.env/ }));
    go();
    await flush();
    expect(sent()).toEqual([{ project_id: "p", branch: "a", base: null, link_deps: false, copy_env: true }]);
    const links = { linked: [], skipped: [], copied: [".env"], notCopied: ["ui/.env.local"] };
    expect(onCreated).toHaveBeenCalledWith("a", "w3", links);
    expect(linkNotes(links)).toEqual(["Kopyalandı: .env.", "Kopyalanamadı: ui/.env.local."]);
  });

  it("uzun süren işi aynı istekle izler, bu sırada ikinci kez gönderilemez", async () => {
    answers = [{ state: "running" }, { state: "running" }, { state: "done", worktree_id: "w1" }];
    await open();
    type("a");
    go();
    await flush();
    expect(screen.getByRole("status").textContent).toContain("Oluşturuluyor");
    fireEvent.submit(document.querySelector("form")!);
    await flush(CREATE_POLL_MS * 2 + 10);
    expect(sent()).toHaveLength(3);
    expect(new Set(sent().map((x) => JSON.stringify(x))).size).toBe(1);
    expect(onCreated).toHaveBeenCalledTimes(1);
  });

  it("ret nedeni okunur yazılır, form açık kalır ve düzeltilip yeniden denenir", async () => {
    answers = [{ state: "refused", reason: "exists" }, new Error("Bağlantı yok"), { state: "done", worktree_id: "w1" }];
    await open();
    type("var");
    go();
    await flush();
    expect(screen.getByRole("alert").textContent).toContain("zaten var");
    go();
    await flush();
    expect(screen.getByRole("alert").textContent).toBe("Bağlantı yok");
    go();
    await flush();
    expect(onCreated).toHaveBeenCalledTimes(1);
  });

  it("\"Kapat, arkada sürsün\" sonrası oluşturulamazsa neden üst çubukta söylenir", async () => {
    useStore.setState({ notice: "" });
    answers = [{ state: "running" }, { state: "refused", reason: "timeout" }];
    await open();
    type("a");
    go();
    await flush();
    cleanup(); // pencere kapandı, iş sürüyor
    await flush(CREATE_POLL_MS + 10);
    expect(useStore.getState().notice).toBe("Git 60 saniyede bitirmedi; değişiklik geri alındı.");
  });

  it("yarım kalan işte silinmediği söylenir, git satırı eklenir", () => {
    expect(createRefusal({ state: "refused", reason: "timeout_partial" })).toContain("silinmedi");
    expect(createRefusal({ state: "refused", reason: "failed", detail: "fatal: disk" })).toBe("Worktree oluşturulamadı. (git: fatal: disk)");
  });
});

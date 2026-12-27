// @vitest-environment jsdom
// Worktree değişiklik görüntüleyicisi: liste, klavye, kapsam, kırpma/ikili notu, HTML enjeksiyonu, yenile, kopma.
import { createElement } from "react";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { WorktreeInfo } from "../lib/protocol.gen";

const m = vi.hoisted(() => ({ files: vi.fn(), diff: vi.fn(), overview: vi.fn(), merge: vi.fn(), commit: vi.fn() }));
vi.mock("../app/actions", async (importOriginal) => ({
  ...await importOriginal<typeof import("../app/actions")>(),
  worktreeFiles: m.files, worktreeDiff: m.diff, worktreeOverview: m.overview, mergeWorktree: m.merge, commitWorktree: m.commit,
}));

import { useStore } from "../lib/store";
import { WorktreeDiffDialog } from "./WorktreeDiff";

const wt = (over: Partial<WorktreeInfo> = {}): WorktreeInfo => ({
  id: "w1", path: "C:\\kod alanı\\çalışma", branch: "özellik/x", detached: false, is_main: false, missing: false,
  prunable: false, locked: false, lock_reason: null, changed: 2, commit: null, merged: false, terminals: [],
  removable: false, blocked_reason: null, ...over,
});
const F = [
  { path: "a.txt", status: "M", additions: 1, deletions: 1, binary: false },
  { path: "klasör/şu dosya.txt", status: "?", additions: null, deletions: null, binary: false },
  { path: "resim.png", status: "A", additions: null, deletions: null, binary: true },
];
const text = (p: string) => `--- a/${p}\n+++ b/${p}\n@@ -7 +7 @@\n-eski ${p}\n+<img src=x onerror=alert(1)>\n`;
const show = (w = wt()) => render(createElement(WorktreeDiffDialog, { projectId: "p1", w, onClose: () => undefined }));

beforeEach(() => {
  m.files.mockImplementation(async (_p, id, scope) => ({ project_id: "p1", worktree_id: id, scope, files: F, truncated: false }));
  m.diff.mockImplementation(async (_p, _w, scope, path) => ({ path, scope, diff: text(path), truncated: false, binary: path.endsWith(".png") }));
  m.overview.mockResolvedValue({ project_id: "p1", available: true, base_branch: "master", items: [{ info: wt(), ahead: 2, behind: 1 }] });
});
afterEach(() => { cleanup(); vi.clearAllMocks(); });

describe("WorktreeDiffDialog", () => {
  it("ilk dosyanın diff'ini satır numarası ve işaretle gösterir; içerik HTML olmaz", async () => {
    const { baseElement } = show();
    await screen.findByText("<img src=x onerror=alert(1)>");
    expect(baseElement.querySelector("img")).toBeNull();
    const add = baseElement.querySelector('[data-kind="add"]')!;
    expect(add.querySelector(".wtd-sign")!.textContent).toBe("+");
    expect([...add.querySelectorAll(".wtd-no")].map((n) => n.getAttribute("data-n"))).toEqual(["", "7"]);
    expect(baseElement.querySelector('[data-kind="del"] .wtd-sign')!.textContent).toBe("-");
    expect(await screen.findByText("master dalına göre 2 önde, 1 geride")).toBeTruthy();
  });

  it("ok tuşları ve End dosya değiştirir; hızlı geçişte yalnız durulan dosya istenir", async () => {
    show();
    await screen.findByText("eski a.txt");
    m.diff.mockClear();
    const list = screen.getByRole("listbox");
    fireEvent.keyDown(list, { key: "ArrowDown" });
    expect(screen.getAllByRole("option")[1].getAttribute("aria-selected")).toBe("true");
    expect(document.activeElement).toBe(screen.getAllByRole("option")[1]);
    fireEvent.keyDown(list, { key: "End" });
    fireEvent.keyDown(list, { key: "ArrowDown" }); // sonda kalır
    expect(await screen.findByText("İkili dosya: metin farkı yok.")).toBeTruthy();
    expect(m.diff.mock.calls.map((c) => c[3])).toEqual(["resim.png"]);
  });

  it("geç gelen eski yanıt seçili dosyanın üstüne yazmaz", async () => {
    let late: (v: unknown) => void = () => undefined;
    m.diff.mockImplementationOnce(() => new Promise((r) => { late = r; }));
    show();
    await waitFor(() => expect(m.diff).toHaveBeenCalledTimes(1));
    fireEvent.click(screen.getAllByRole("option")[1]);
    await screen.findByText("eski klasör/şu dosya.txt");
    await act(async () => late({ path: "a.txt", scope: "work", diff: text("a.txt"), truncated: false, binary: false }));
    expect(screen.queryByText("eski a.txt")).toBeNull();
  });

  it("kapsam değişince dalın commit'leri istenir; temiz worktree doğrudan bu kapsamla açılır; ana klasörde kapsam yok", async () => {
    show();
    await screen.findByText("eski a.txt");
    fireEvent.click(screen.getByRole("radio", { name: "Dalın commit'leri" }));
    await waitFor(() => expect(m.diff.mock.lastCall?.[2]).toBe("branch"));
    cleanup();
    m.files.mockClear();
    show(wt({ changed: 0 }));
    await waitFor(() => expect(m.files.mock.calls[0]?.[2]).toBe("branch"));
    cleanup();
    show(wt({ is_main: true, changed: 0 }));
    await waitFor(() => expect(m.files.mock.lastCall?.[2]).toBe("work"));
    expect(screen.queryByRole("radiogroup")).toBeNull();
  });

  it("kırpılmış diff ve liste söylenir", async () => {
    m.files.mockResolvedValue({ project_id: "p1", worktree_id: "w1", scope: "work", files: F, truncated: true });
    m.diff.mockResolvedValue({ path: "a.txt", scope: "work", diff: text("a.txt"), truncated: true, binary: false });
    show();
    expect(await screen.findByText(/yalnız başı gösteriliyor/)).toBeTruthy();
    expect(screen.getByText("3+ dosya")).toBeTruthy();
  });

  it("yenile seçimi korur ve diff'i yeniden okur; bağlantı koparsa eldeki diff kalır, hata yazılır", async () => {
    show();
    await screen.findByText("eski a.txt");
    fireEvent.click(screen.getAllByRole("option")[1]);
    await screen.findByText("eski klasör/şu dosya.txt");
    m.diff.mockClear();
    fireEvent.click(screen.getByRole("button", { name: "Yenile" }));
    await waitFor(() => expect(m.diff.mock.calls.map((c) => c[3])).toEqual(["klasör/şu dosya.txt"]));
    m.files.mockRejectedValueOnce(new Error("Bağlantı yok"));
    await waitFor(() => expect((screen.getByRole("button", { name: "Yenile" }) as HTMLButtonElement).disabled).toBe(false));
    m.diff.mockRejectedValue(new Error("Bağlantı yok"));
    fireEvent.click(screen.getByRole("button", { name: "Yenile" }));
    expect((await screen.findAllByRole("alert"))[0].textContent).toBe("Bağlantı yok");
    await waitFor(() => expect(screen.getAllByRole("alert")).toHaveLength(2)); // liste + diff
    expect(screen.getAllByRole("option")).toHaveLength(3);
    expect(screen.getByText("eski klasör/şu dosya.txt")).toBeTruthy();
  });

  it("ana dala birleşme önizlemesi: çakışmasız, çakışan dosyalar ve hesaplanamadı", async () => {
    show();
    await screen.findByText("master dalına göre 2 önde, 1 geride");
    expect(screen.queryByRole("note")).toBeNull();
    const with_ = (conflicts: string[]) => m.overview.mockResolvedValue({ project_id: "p1", available: true, base_branch: "master", items: [{ info: wt(), ahead: 2, behind: 1, conflicts }] });
    with_([]);
    fireEvent.click(screen.getByRole("button", { name: "Yenile" }));
    expect((await screen.findByRole("note")).textContent).toBe("master dalına çakışmadan birleşir.");
    with_(["a.txt", "b.txt"]);
    await waitFor(() => expect((screen.getByRole("button", { name: "Yenile" }) as HTMLButtonElement).disabled).toBe(false));
    fireEvent.click(screen.getByRole("button", { name: "Yenile" }));
    await waitFor(() => expect(screen.getByRole("note").textContent).toBe("master dalına birleşirse 2 dosya çakışır: a.txt, b.txt"));
  });

  it("ana dala birleştirme onay ister, sonucu söyler; değişiklik varsa kapalı, çakışmada düğme yok", async () => {
    const item = (over: object) => ({ project_id: "p1", available: true, base_branch: "master", items: [{ info: wt({ changed: 0 }), ahead: 2, behind: 1, conflicts: [], ...over }] });
    m.overview.mockResolvedValue(item({}));
    const onMerged = vi.fn();
    const onRemove = vi.fn();
    render(createElement(WorktreeDiffDialog, { projectId: "p1", w: wt({ changed: 0 }), onClose: () => undefined, onMerged, onRemove }));
    fireEvent.click(await screen.findByText("master dalına birleştir"));
    expect(m.merge).not.toHaveBeenCalled();
    m.merge.mockResolvedValueOnce({ state: "refused", reason: "main_dirty" });
    fireEvent.click(screen.getByText("Birleştir"));
    expect((await screen.findByRole("alert")).textContent).toContain("Ana klasörde commit'lenmemiş değişiklik var");
    expect(onMerged).not.toHaveBeenCalled();
    m.merge.mockResolvedValueOnce({ state: "done", commits: 2 });
    m.overview.mockResolvedValue(item({ ahead: 0 }));
    fireEvent.click(screen.getByText("master dalına birleştir"));
    fireEvent.click(screen.getByText("Birleştir"));
    expect(await screen.findByText(/2 commit master dalına birleştirildi/)).toBeTruthy();
    expect(screen.queryByText("Worktree'yi sil")).toBeNull(); // hâlâ listelenen dosya var
    m.files.mockResolvedValue({ project_id: "p1", worktree_id: "w1", scope: "branch", files: [], truncated: false });
    await waitFor(() => expect((screen.getByRole("button", { name: "Yenile" }) as HTMLButtonElement).disabled).toBe(false));
    fireEvent.click(screen.getByRole("button", { name: "Yenile" }));
    fireEvent.click(await screen.findByText("Worktree'yi sil"));
    expect(onRemove).toHaveBeenCalledOnce();
    expect(m.merge).toHaveBeenLastCalledWith("p1", "w1", "master", "into_base");
    expect(onMerged).toHaveBeenCalledOnce();
    await waitFor(() => expect(screen.queryByText("master dalına birleştir")).toBeNull());
    cleanup();
    m.overview.mockResolvedValue(item({ info: wt({ changed: 3 }) }));
    show();
    expect(((await screen.findByText("master dalına birleştir")).closest("button") as HTMLButtonElement).disabled).toBe(true);
    cleanup();
    m.overview.mockResolvedValue(item({ conflicts: ["a.txt"] }));
    show();
    await screen.findByText(/1 dosya çakışır/);
    expect(screen.queryByText("master dalına birleştir")).toBeNull();
    const writeText = vi.fn().mockResolvedValue(undefined);
    vi.stubGlobal("navigator", Object.assign(Object.create(navigator), { clipboard: { writeText } }));
    expect(screen.queryByText("Çakışmayı ajana çözdür")).toBeNull(); // bu klasörde ajan yok
    fireEvent.click(screen.getByText("İstemi kopyala"));
    expect(await screen.findByText(/Kopyalandı/)).toBeTruthy();
    expect(writeText.mock.calls[0][0]).toMatch(/git merge master.*a\.txt/);
    vi.unstubAllGlobals();
  });

  it("commit: mesaj ister, görünen listeyi yollar, liste değiştiyse yeniler, sonucu söyler", async () => {
    const onMerged = vi.fn();
    render(createElement(WorktreeDiffDialog, { projectId: "p1", w: wt(), onClose: () => undefined, onMerged }));
    const button = (await screen.findByText("3 dosyayı commit'le")).closest("button") as HTMLButtonElement;
    expect(button.disabled).toBe(true);
    fireEvent.change(screen.getByLabelText("Commit mesajı"), { target: { value: "  Kısayol ekranı " } });
    m.commit.mockResolvedValueOnce({ state: "refused", reason: "changed" });
    const read = m.files.mock.calls.length;
    fireEvent.click(button);
    expect((await screen.findByRole("alert")).textContent).toContain("Dosyalar bu arada değişti");
    await waitFor(() => expect(m.files.mock.calls.length).toBe(read + 1));
    expect((screen.getByLabelText("Commit mesajı") as HTMLInputElement).value).toBe("  Kısayol ekranı "); // yazılan mesaj kaybolmaz
    m.commit.mockResolvedValueOnce({ state: "done", files: 3 });
    m.files.mockResolvedValue({ project_id: "p1", worktree_id: "w1", scope: "work", files: [], truncated: false });
    fireEvent.click(screen.getByText("3 dosyayı commit'le"));
    expect(await screen.findByText(/3 dosya .* dalına commit'lendi/)).toBeTruthy();
    expect(m.commit).toHaveBeenLastCalledWith("p1", "w1", "Kısayol ekranı", F.map((f) => f.path));
    expect(onMerged).toHaveBeenCalledOnce();
    await waitFor(() => expect(screen.queryByLabelText("Commit mesajı")).toBeNull());
  });

  it("commit: yazılan mesaj kapsam değişince ve pencere kapanıp açılınca kaybolmaz; başka klasöre taşınmaz, commit olunca silinir", async () => {
    const box = async () => await screen.findByLabelText("Commit mesajı") as HTMLInputElement;
    show();
    fireEvent.change(await box(), { target: { value: "uzun açıklama" } });
    fireEvent.click(screen.getByRole("radio", { name: "Dalın commit'leri" }));
    await waitFor(() => expect(screen.queryByLabelText("Commit mesajı")).toBeNull());
    fireEvent.click(screen.getByRole("radio", { name: "Commit'lenmemiş" }));
    expect((await box()).value).toBe("uzun açıklama");
    cleanup();
    show(wt({ id: "w2", path: "C:\\baska" }));
    expect((await box()).value).toBe("");
    cleanup();
    show();
    expect((await box()).value).toBe("uzun açıklama");
    m.commit.mockResolvedValueOnce({ state: "done", files: 3 });
    fireEvent.click(screen.getByText("3 dosyayı commit'le"));
    await screen.findByText(/3 dosya .* dalına commit'lendi/);
    cleanup();
    show();
    expect((await box()).value).toBe("");
  });

  it("commit ya da birleştirme sürerken pencere kapanırsa hata üst çubukta söylenir", async () => {
    useStore.setState({ notice: "" });
    let fail: (e: Error) => void = () => undefined;
    let done: (v: unknown) => void = () => undefined;
    m.commit.mockImplementationOnce(() => new Promise((_, no) => { fail = no; }));
    show();
    fireEvent.change(await screen.findByLabelText("Commit mesajı"), { target: { value: "x" } });
    fireEvent.click(screen.getByText("3 dosyayı commit'le"));
    cleanup();
    await act(async () => fail(new Error("Bağlantı koptu")));
    expect(useStore.getState().notice).toBe("Bağlantı koptu");
    m.merge.mockImplementationOnce(() => new Promise((ok) => { done = ok; }));
    const temiz = wt({ changed: 0 });
    m.overview.mockResolvedValue({ project_id: "p1", available: true, base_branch: "master", items: [{ info: temiz, ahead: 2, behind: 0 }] });
    show(temiz);
    fireEvent.click(await screen.findByText("master dalına birleştir"));
    fireEvent.click(screen.getByText("Birleştir"));
    cleanup();
    await act(async () => done({ state: "refused", reason: "main_dirty" }));
    expect(useStore.getState().notice).toContain("Ana klasörde commit'lenmemiş değişiklik var");
  });

  it("commit: sır taşıyabilecek dosyada uyarır, çakışmada kapalı, kesik listede ve ayrık HEAD'de yok", async () => {
    const files = (list: object[], truncated = false) => m.files.mockResolvedValue({ project_id: "p1", worktree_id: "w1", scope: "work", files: list, truncated });
    files([{ ...F[0], path: "api/.env" }, { ...F[0], path: ".env.example" }]);
    show();
    expect((await screen.findByRole("note")).textContent).toBe("Şifre ya da anahtar içerebilir: api/.env");
    cleanup();
    files([{ ...F[0], status: "U" }]);
    show();
    fireEvent.change(await screen.findByLabelText("Commit mesajı"), { target: { value: "x" } });
    expect((screen.getByText("1 dosyayı commit'le").closest("button") as HTMLButtonElement).disabled).toBe(true);
    cleanup();
    files(F, true);
    show();
    await screen.findAllByRole("option");
    expect(screen.queryByLabelText("Commit mesajı")).toBeNull();
    cleanup();
    files(F);
    show(wt({ branch: null, detached: true }));
    await screen.findAllByRole("option");
    expect(screen.queryByLabelText("Commit mesajı")).toBeNull();
  });

  it("ana daldaki yenilikleri worktree'ye alma: onay ister, yönü yollar, geride değilse düğme yok", async () => {
    const item = (over: object) => ({ project_id: "p1", available: true, base_branch: "master", items: [{ info: wt({ changed: 0 }), ahead: 0, behind: 3, conflicts: null, ...over }] });
    m.overview.mockResolvedValue(item({}));
    render(createElement(WorktreeDiffDialog, { projectId: "p1", w: wt({ changed: 0 }), onClose: () => undefined }));
    fireEvent.click(await screen.findByText("master dalındaki yenilikleri al"));
    expect(screen.getByText(/master dalından 3 commit/)).toBeTruthy();
    m.merge.mockResolvedValueOnce({ state: "refused", reason: "main_dirty" });
    fireEvent.click(screen.getByText("Al"));
    expect((await screen.findByRole("alert")).textContent).toContain("Bu worktree'de commit'lenmemiş değişiklik var");
    m.merge.mockResolvedValueOnce({ state: "done", commits: 3 });
    m.overview.mockResolvedValue(item({ behind: 0 }));
    fireEvent.click(screen.getByText("master dalındaki yenilikleri al"));
    fireEvent.click(screen.getByText("Al"));
    expect(await screen.findByText("master dalından 3 commit bu dala alındı.")).toBeTruthy();
    expect(m.merge).toHaveBeenLastCalledWith("p1", "w1", "master", "from_base");
    await waitFor(() => expect(screen.queryByText("master dalındaki yenilikleri al")).toBeNull());
    cleanup();
    m.overview.mockResolvedValue(item({ info: wt({ changed: 2 }), ahead: 1, conflicts: [] }));
    show();
    expect(((await screen.findByText("master dalındaki yenilikleri al")).closest("button") as HTMLButtonElement).disabled).toBe(true);
    expect(screen.getAllByText("Önce bu worktree'deki değişiklikleri commit'le.")).toHaveLength(1);
  });

  it("değişiklik yoksa boş durum, diff istenmez", async () => {
    m.files.mockResolvedValue({ project_id: "p1", worktree_id: "w1", scope: "work", files: [], truncated: false });
    show();
    expect(await screen.findByText("Commit'lenmemiş değişiklik yok.")).toBeTruthy();
    expect(m.diff).not.toHaveBeenCalled();
  });
});

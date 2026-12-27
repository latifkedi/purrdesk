// @vitest-environment jsdom
// Denetim 03: Tanışma cevapları (silme, baştan başla, dil değişimi, ek not), sayaç, vault yönlendirmesi, taslak kaydı.
import { readFileSync } from "node:fs";
import { createElement } from "react";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { TanismaCategory, TanismaGetResult, TanismaQuestion } from "../../lib/protocol.gen";
import { useStore } from "../../lib/store";

const rpc = vi.hoisted(() => ({
  fetchTanisma: vi.fn(),
  saveTanismaDraft: vi.fn(),
  finishTanisma: vi.fn(),
  closeTanisma: vi.fn(),
  openTanismaDismissWarning: vi.fn(),
  closeTanismaDismissWarning: vi.fn(),
  confirmDismissTanisma: vi.fn(),
  openSetupAtVault: vi.fn(),
}));
vi.mock("../../app/actions/tanismaActions", () => rpc);
vi.mock("../../app/actions/setupActions", () => rpc);

const { TanismaDialog, TanismaWizard } = await import("./TanismaWizard");

const bank = (lang: "tr" | "en") => JSON.parse(
  readFileSync(new URL(`../../../../daemon/src/masa_daemon/setup/tanisma_sorulari.${lang}.json`, import.meta.url.replace(/^http:\/\/localhost:\d+/, "file://")), "utf8"),
) as { kategoriler: TanismaCategory[]; sorular: TanismaQuestion[] };
const BANK = { tr: bank("tr"), en: bank("en") };

function makeData(lang: "tr" | "en", state: Partial<TanismaGetResult["state"]> = {}): TanismaGetResult {
  return {
    state: {
      status: "devam_ediyor", lang, mode: "hizli", current_index: 0, answers: {}, skipped: [], answered_count: 0,
      total_count: BANK[lang].sorular.length, quick_count: 6, vault_ready: true, vault_synced: false,
      profile_rel_path: "00-ozet/x.md", private_rel_path: "ozel/x.md", profile_protected: false, e4_uyari: false,
      ...state,
    },
    categories: BANK[lang].kategoriler,
    questions: BANK[lang].sorular,
    profile_preview: "",
  };
}

const q02 = (lang: "tr" | "en") => BANK[lang].sorular.find((q) => q.id === "q02_dil_ton")!;
const quickIdx = (id: string) => BANK.tr.sorular.filter((q) => q.hizli).findIndex((q) => q.id === id);
const flush = () => act(async () => { await Promise.resolve(); await Promise.resolve(); });
const ok = { data: null, error: null };

const save = vi.fn();
const props = (data: TanismaGetResult) => ({
  data, onChangeLang: async () => {}, onSaveDraft: save, onFinish: rpc.finishTanisma, onClose: () => {},
});

beforeEach(() => {
  vi.clearAllMocks();
  save.mockResolvedValue(ok);
  rpc.saveTanismaDraft.mockResolvedValue(ok);
});
afterEach(() => { cleanup(); vi.useRealTimers(); });

describe("B1: silinen ve atlanan cevap", () => {
  it("seçim kaldırılınca anahtar boş metinle gönderilir", async () => {
    const opt = q02("tr").secenekler![0];
    render(createElement(TanismaWizard, props(makeData("tr", {
      current_index: quickIdx("q02_dil_ton"), answers: { q02_dil_ton: opt },
    }))));
    fireEvent.click(screen.getByRole("radio", { name: opt }));
    fireEvent.click(screen.getByRole("button", { name: "İleri" }));
    await flush();
    expect(save.mock.calls.at(-1)![0].answers).toMatchObject({ q02_dil_ton: "" });
  });

  it("Atla cevabı boş metinle gönderir", async () => {
    render(createElement(TanismaWizard, props(makeData("tr", { answers: { q01_hitap: "Deniz" } }))));
    fireEvent.click(screen.getByRole("button", { name: "Atla" }));
    await flush();
    expect(save.mock.calls.at(-1)![0].answers).toMatchObject({ q01_hitap: "" });
  });

  it("Baştan başla kayıtlı cevapları tek tek temizler", async () => {
    vi.useFakeTimers();
    rpc.fetchTanisma.mockResolvedValue({ data: makeData("tr", { answers: { q01_hitap: "Deniz" } }), error: null });
    useStore.setState({ tanismaOpen: true, tanismaIntent: "restart", tanismaStatus: "tamamlandi" });
    Object.assign(useStore.getInitialState(), useStore.getState());
    render(createElement(TanismaDialog));
    await act(async () => { await vi.advanceTimersByTimeAsync(10); });
    expect(rpc.saveTanismaDraft.mock.calls[0][0].answers).toEqual({ q01_hitap: "" });
  });

  it("Baştan başla cevapları silemezse hatayı gösterir, Tekrar dene yeniden siler", async () => {
    vi.useFakeTimers();
    rpc.fetchTanisma.mockResolvedValue({ data: makeData("tr", { answers: { q01_hitap: "Deniz" } }), error: null });
    rpc.saveTanismaDraft.mockResolvedValueOnce({ data: null, error: "Yanıt gelmedi" });
    useStore.setState({ tanismaOpen: true, tanismaIntent: "restart", tanismaStatus: "tamamlandi" });
    Object.assign(useStore.getInitialState(), useStore.getState());
    render(createElement(TanismaDialog));
    await act(async () => { await vi.advanceTimersByTimeAsync(10); });
    expect(screen.getByRole("alert").textContent).toBe("Yanıt gelmedi");
    expect(screen.queryByTestId("tanisma-sihirbazi")).toBeNull();
    const before = rpc.saveTanismaDraft.mock.calls.length;
    fireEvent.click(screen.getByRole("button", { name: "Tekrar dene" }));
    await act(async () => { await vi.advanceTimersByTimeAsync(10); });
    expect(rpc.saveTanismaDraft.mock.calls.length).toBe(before + 1);
    expect(screen.getByTestId("tanisma-sihirbazi")).toBeTruthy();
  });
});

describe("B2: dil değişimi seçimleri korur", () => {
  it("tekli seçim yeni dilin seçeneğine taşınır ve kaydedilir", async () => {
    vi.useFakeTimers();
    const at = quickIdx("q02_dil_ton");
    const answers = { q02_dil_ton: q02("tr").secenekler![0] };
    const view = render(createElement(TanismaWizard, props(makeData("tr", { current_index: at, answers }))));
    view.rerender(createElement(TanismaWizard, props(makeData("en", { current_index: at, answers }))));
    await act(async () => { await vi.advanceTimersByTimeAsync(10); });
    const en = q02("en").secenekler![0];
    expect(screen.getByRole("radio", { name: en }).getAttribute("aria-checked")).toBe("true");
    expect(save.mock.calls.at(-1)![0]).toMatchObject({ lang: "en", answers: { q02_dil_ton: en } });
  });
});

describe("B10: tekli seçimde ek not", () => {
  it("not yazmak seçimi silmez", () => {
    const opt = q02("tr").secenekler![1];
    render(createElement(TanismaWizard, props(makeData("tr", {
      current_index: quickIdx("q02_dil_ton"), answers: { q02_dil_ton: opt },
    }))));
    fireEvent.change(screen.getByLabelText("İstersen kısa ek not ekle…"), { target: { value: "ama kısa" } });
    expect(screen.getByRole("radio", { name: opt }).getAttribute("aria-checked")).toBe("true");
  });
});

describe("klavye", () => {
  it("metin alanında Enter sonraki soruya geçer", async () => {
    render(createElement(TanismaWizard, props(makeData("tr"))));
    const first = screen.getByTestId("tanisma-soru-karti").textContent;
    fireEvent.keyDown(screen.getByTestId("tanisma-soru-karti").querySelector("input")!, { key: "Enter" });
    await flush();
    expect(screen.getByTestId("tanisma-soru-karti").textContent).not.toBe(first);
  });
});

describe("B9: hızlı kip sayacı ve son soru", () => {
  it("sayaç görünür sorulara göre sayar", () => {
    render(createElement(TanismaWizard, props(makeData("tr"))));
    expect(screen.getByTestId("tanisma-sihirbazi").textContent).toContain("0 / 6 yanıtlandı");
  });
  it("son soruda tek 'Özete geç' kalır", () => {
    render(createElement(TanismaWizard, props(makeData("tr", { current_index: 5 }))));
    expect(screen.getAllByRole("button", { name: "Özete geç" })).toHaveLength(1);
  });
});

describe("B12: vault yokken bitiş ekranı", () => {
  it("vault kurulumuna götüren düğme kalır", async () => {
    const data = makeData("tr", { vault_ready: false });
    rpc.finishTanisma.mockResolvedValue({
      data: { state: data.state, profile_written: false, private_written: false, profile_protected: false, profile_preview: "", message: "m" },
      error: null,
    });
    render(createElement(TanismaWizard, { ...props(data), initialStage: "review" }));
    fireEvent.click(screen.getByRole("button", { name: "Yerel olarak kaydet ve bitir" }));
    await flush();
    fireEvent.click(screen.getByRole("button", { name: "Vault kurulumuna git" }));
    expect(rpc.openSetupAtVault).toHaveBeenCalled();
  });
});

describe("B13: kapatırken bekleyen taslak", () => {
  it("1,2 sn dolmadan kapanınca taslak yine yazılır", () => {
    useStore.setState({ tanismaStatus: "devam_ediyor" });
    const view = render(createElement(TanismaWizard, props(makeData("tr"))));
    fireEvent.change(screen.getByTestId("tanisma-soru-karti").querySelector("input")!, { target: { value: "Deniz" } });
    view.unmount();
    expect(save).toHaveBeenCalledTimes(1);
    expect(save.mock.calls[0][0].answers).toMatchObject({ q01_hitap: "Deniz" });
  });
  it("reddetmeyle kapanınca taslak yazılmaz (reddi geri almasın)", () => {
    useStore.setState({ tanismaStatus: "devam_ediyor" });
    const view = render(createElement(TanismaWizard, props(makeData("tr"))));
    fireEvent.change(screen.getByTestId("tanisma-soru-karti").querySelector("input")!, { target: { value: "Deniz" } });
    useStore.setState({ tanismaStatus: "reddedildi" });
    view.unmount();
    expect(save).not.toHaveBeenCalled();
  });
});

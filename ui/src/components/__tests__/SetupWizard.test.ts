// @vitest-environment jsdom
// Denetim 03: kurulum sihirbazının ilk 5 dakikası (neden ilerlenemiyor, Enter, taslak, dil, araç satırı).
import { createElement } from "react";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { SetupStatus, WizardState } from "../../lib/protocol.gen";

const rpc = vi.hoisted(() => ({
  fetchWizardStatus: vi.fn(),
  inspectVaultPath: vi.fn(),
  scanCodeProjects: vi.fn(),
  submitWizard: vi.fn(),
  installSetupTargets: vi.fn(),
  cancelSetup: vi.fn(),
}));
vi.mock("../../app/actions", () => rpc);

const { SetupWizard } = await import("../SetupWizard");

const status = (patch: Partial<SetupStatus> = {}): SetupStatus => ({
  tools: [
    { target: "claude", state: "yok", version: null, manual_url: "https://example.invalid/c" },
    { target: "agy", state: "kurulu", version: "1", manual_url: "https://example.invalid/a" },
  ],
  busy: null,
  last: [],
  config: null,
  ...patch,
});

const wizardState = (patch: Partial<WizardState> = {}): WizardState => ({
  current_step: "dil", lang: "tr", user_name: "", vault_root: "", code_root: "",
  selected_tools: ["claude", "agy"], skill_profile: "yazilim", completed: false,
  detected_tools: [], ...patch,
});

const open = (props: Record<string, unknown> = {}) =>
  render(createElement(SetupWizard, { status: status(), onDismiss: () => {}, onCompleted: () => {}, ...props }));

const click = (name: string | RegExp) => fireEvent.click(screen.getByRole("button", { name }));
const stepId = () => document.querySelector('[data-testid^="sihirbaz-adim-"]')?.getAttribute("data-testid")?.replace("sihirbaz-adim-", "");
const flush = () => act(async () => { await Promise.resolve(); });

beforeEach(() => {
  localStorage.clear();
  vi.clearAllMocks();
  rpc.fetchWizardStatus.mockResolvedValue(wizardState());
  rpc.inspectVaultPath.mockResolvedValue({ result: { path: "D:/V", mode: "yeni_iskelet", can_write: true }, error: null });
  rpc.scanCodeProjects.mockResolvedValue({ projects: [], error: null });
});
afterEach(() => cleanup());

describe("neden ilerlenemiyor ve Enter", () => {
  it("vault adımında İleri pasifken nedeni yazar", async () => {
    open({ initialStep: "vault" });
    await flush();
    expect(screen.getByTestId("sihirbaz-neden-engel").textContent).toContain("Vault klasörünün tam yolunu yaz");
    fireEvent.change(screen.getByLabelText("Vault yeri"), { target: { value: "D:/V" } });
    expect(screen.getByTestId("sihirbaz-neden-engel").textContent).toContain("Klasörü denetle");
  });

  it("vault yolunda Enter önce denetler, sonra ilerletir", async () => {
    open({ initialStep: "vault" });
    await flush();
    const input = screen.getByLabelText("Vault yeri");
    fireEvent.change(input, { target: { value: "D:/V" } });
    fireEvent.keyDown(input, { key: "Enter" });
    await flush();
    expect(rpc.inspectVaultPath).toHaveBeenCalledWith("D:/V", "tr");
    expect(stepId()).toBe("vault");
    fireEvent.keyDown(screen.getByLabelText("Vault yeri"), { key: "Enter" });
    expect(stepId()).toBe("kod");
  });

  it("hitap alanında ve seçili dil kartında Enter ilerletir", async () => {
    open();
    await flush();
    fireEvent.keyDown(screen.getByRole("radio", { name: /Türkçe/ }), { key: "Enter" });
    expect(stepId()).toBe("hitap");
    fireEvent.keyDown(screen.getByLabelText("Hitap"), { key: "Enter" });
    expect(stepId()).toBe("vault");
  });

  it("dil kartlarında ok tuşu seçimi taşır", async () => {
    open();
    await flush();
    fireEvent.keyDown(screen.getByRole("radio", { name: /Türkçe/ }), { key: "ArrowRight" });
    expect(screen.getByRole("radio", { name: /English/ }).getAttribute("aria-checked")).toBe("true");
  });
});

describe("yarıda kalan ilerleme ve dil", () => {
  it("kapatıp yeniden açınca adım ve seçimler geri gelir", async () => {
    const first = open();
    await flush();
    click("İleri");
    fireEvent.change(screen.getByLabelText("Hitap"), { target: { value: "Deniz" } });
    first.unmount();
    open();
    await flush();
    expect(stepId()).toBe("hitap");
    expect((screen.getByLabelText("Hitap") as HTMLInputElement).value).toBe("Deniz");
  });

  it("kurulum bitince taslak silinir", async () => {
    rpc.submitWizard.mockResolvedValue(null);
    const first = open({ initialStep: "vault" });
    await flush();
    fireEvent.change(screen.getByLabelText("Vault yeri"), { target: { value: "D:/V" } });
    click("Klasörü denetle");
    await flush();
    for (let i = 0; i < 3; i++) click("İleri");
    click("Kur");
    await flush();
    first.unmount();
    open();
    await flush();
    expect(stepId()).toBe("dil");
  });

  it("geç gelen durum yanıtı seçilen dili ezmez, boş alanları doldurur", async () => {
    let resolve: (ws: WizardState) => void = () => {};
    rpc.fetchWizardStatus.mockReturnValue(new Promise<WizardState>((r) => { resolve = r; }));
    open();
    fireEvent.click(screen.getByRole("radio", { name: /English/ }));
    await act(async () => { resolve(wizardState({ lang: "tr", user_name: "Deniz" })); });
    expect(screen.getByRole("radio", { name: /English/ }).getAttribute("aria-checked")).toBe("true");
    click("Next");
    expect((screen.getByLabelText("Name") as HTMLInputElement).value).toBe("Deniz");
  });

  it("dil değişimi diğer seçimleri bozmaz", async () => {
    open();
    await flush();
    click("İleri");
    fireEvent.change(screen.getByLabelText("Hitap"), { target: { value: "Deniz" } });
    click("Geri");
    fireEvent.click(screen.getByRole("radio", { name: /English/ }));
    click("Next");
    expect((screen.getByLabelText("Name") as HTMLInputElement).value).toBe("Deniz");
  });
});

describe("kod ve araç adımları", () => {
  it("0 proje bulununca söyler", async () => {
    open({ initialStep: "kod" });
    await flush();
    fireEvent.change(screen.getByLabelText("Kod klasörü"), { target: { value: "D:/Kod" } });
    click("Git projelerini bul");
    await flush();
    expect(screen.getByTestId("sihirbaz-proje-yok").textContent).toContain("0 proje");
  });

  it("kurulum bitince araç algılaması tazelenir ve Kur düğmesi kalkar", async () => {
    const view = open({ initialStep: "araclar" });
    await flush();
    expect(rpc.fetchWizardStatus).toHaveBeenCalledTimes(1);
    rpc.fetchWizardStatus.mockResolvedValue(wizardState({
      detected_tools: [{ target: "claude", state: "kurulu", version: "2", path: null, manual_url: "x" }],
    }));
    view.rerender(createElement(SetupWizard, {
      status: status({ last: [{ target: "claude", phase: "bitti" }] }), onDismiss: () => {}, onCompleted: () => {}, initialStep: "araclar",
    }));
    await flush();
    const row = screen.getByTestId("sihirbaz-arac-claude");
    expect(row.textContent).toContain("Kurulu · 2");
    expect(row.textContent).not.toContain("Kurulu değil");
  });

  it("'Yalnız terminal' aç/kapa önceki araç seçimini geri getirir", async () => {
    open({ initialStep: "araclar" });
    await flush();
    const box = (id: string) => screen.getByTestId(`sihirbaz-arac-${id}`).querySelector("input") as HTMLInputElement;
    fireEvent.click(box("claude"));
    expect(box("claude").checked).toBe(false);
    const terminal = screen.getByLabelText(/Yalnız terminal/);
    fireEvent.click(terminal);
    fireEvent.click(terminal);
    expect(box("claude").checked).toBe(false);
    expect(box("agy").checked).toBe(true);
  });

  it("kod klasörü değişince önceki klasörün projeleri listede ve kayıtta kalmaz", async () => {
    rpc.scanCodeProjects.mockResolvedValue({ projects: [{ id: "eski", name: "Eski Proje", rel_code_path: "eski", selected: true }], error: null });
    open({ initialStep: "kod" });
    const input = screen.getByLabelText("Kod klasörü");
    fireEvent.change(input, { target: { value: "D:/Kod" } });
    click("Git projelerini bul");
    expect(await screen.findByText(/Eski Proje/)).toBeTruthy();
    fireEvent.change(input, { target: { value: "D:/Baska" } });
    expect(screen.queryByText(/Eski Proje/)).toBeNull();
    // sürerken yol değişen taramanın geç gelen sonucu da alınmaz
    let bitir: (v: unknown) => void = () => undefined;
    rpc.scanCodeProjects.mockReturnValue(new Promise((r) => { bitir = r; }));
    click("Git projelerini bul");
    fireEvent.change(input, { target: { value: "D:/Ucuncu" } });
    await act(async () => bitir({ projects: [{ id: "gec", name: "Geç Proje", rel_code_path: "gec", selected: true }], error: null }));
    expect(screen.queryByText(/Geç Proje/)).toBeNull();
    expect(screen.queryByTestId("sihirbaz-proje-yok")).toBeNull();
  });
});

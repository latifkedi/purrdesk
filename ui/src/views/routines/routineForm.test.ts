// @vitest-environment jsdom
// Rutin formu: cron bilmeden "her gün / seçili günler şu saatte"; aralık birimi; düzenlemede aynı biçim geri gelir.
import { createElement } from "react";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

const m = vi.hoisted(() => ({ request: vi.fn() }));
vi.mock("../../app/connection", () => ({ client: { request: m.request } }));
vi.mock("../../app/actions", () => ({ setSetting: vi.fn(() => Promise.resolve()) }));
vi.mock("../panels/ComponentCard", () => ({ ComponentCard: () => null }));
const { Routines } = await import("./Routines");
const { useStore } = await import("../../lib/store");
const { routineDrafts } = await import("../../lib/routines");

const saved = () => m.request.mock.calls.filter((c) => c[0] === "routines.create" || c[0] === "routines.update").map((c) => c[1]);
const flush = () => act(async () => { await vi.advanceTimersByTimeAsync(10); });
let list: unknown[] = [];

beforeEach(() => {
  vi.useFakeTimers();
  list = [];
  routineDrafts.clear();
  m.request.mockReset().mockImplementation(async (cmd: string) => (cmd === "routines.list" ? { routines: list, kill_switch: false } : {}));
});
afterEach(() => { cleanup(); vi.useRealTimers(); });
const set = (label: string, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } });
const save = async () => { fireEvent.click(screen.getByRole("button", { name: "Kaydet" })); await flush(); };

it("varsayılan belirli saattir; gün kapatınca cron günleri yazılır, gün kalmazsa söylenir", async () => {
  render(createElement(Routines));
  await flush();
  fireEvent.click(screen.getByRole("button", { name: "Yeni rutin" }));
  set("Ad", "Rapor");
  set("Komut", "python");
  set("Saat (yerel)", "18:05");
  for (const d of ["Cmt", "Paz"]) fireEvent.click(screen.getByRole("button", { name: d }));
  await save();
  expect(saved()[0]).toMatchObject({ schedule: "cron", cron: "5 18 * * 1,2,3,4,5", interval_s: null, run_at: null });

  fireEvent.click(screen.getByRole("button", { name: "Yeni rutin" }));
  set("Ad", "Boş gün");
  set("Komut", "python");
  for (const d of ["Pzt", "Sal", "Çar", "Per", "Cum", "Cmt", "Paz"]) fireEvent.click(screen.getByRole("button", { name: d }));
  await save();
  expect(screen.getByRole("alert").textContent).toBe("Saati ve en az bir günü seç");
  expect(saved()).toHaveLength(1);
});

it("aralık birimi saniyeye çevrilir; boş komut ne olduğu belli bir iletiyle reddedilir", async () => {
  render(createElement(Routines));
  await flush();
  fireEvent.click(screen.getByRole("button", { name: "Yeni rutin" }));
  set("Ad", "Yoklama");
  set("Zamanlama", "interval");
  expect((screen.getByLabelText("Ne sıklıkla") as HTMLInputElement).value).toBe("1");
  set("Ne sıklıkla", "15");
  set("Birim", "60");
  await save();
  expect(screen.getByRole("alert").textContent).toBe("Komut boş olamaz");
  set("Komut", "git");
  await save();
  expect(saved()[0]).toMatchObject({ schedule: "interval", interval_s: 900, cron: null });
});

it("düzenlemede basit cron belirli saat, karmaşık cron gelişmiş olarak açılır", async () => {
  const r = { id: "r1", name: "A", description: "", schedule: "cron", interval_s: null, cron: "0 9 * * 1-5", run_at: null, action: "command", command: "git", args: [], profile: null, prompt: null, cwd: null, timeout_s: 60, enabled: true, failure_count: 0, max_failures: 3, next_run_at: null, last_run_at: null, last_status: null, last_error: null, running: false, created_at: 1, updated_at: 2 };
  list = [r, { ...r, id: "r2", name: "B", cron: "*/10 8-18 * * *", updated_at: 1 }];
  render(createElement(Routines));
  await flush();
  expect(screen.getByText("Hafta içi 09:00")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Düzenle: A" }));
  expect((screen.getByLabelText("Zamanlama") as HTMLSelectElement).value).toBe("daily");
  expect(screen.getByRole("button", { name: "Cmt" }).getAttribute("aria-pressed")).toBe("false");
  fireEvent.click(screen.getByRole("button", { name: "Düzenle: B" }));
  expect((screen.getByLabelText("Zamanlama") as HTMLSelectElement).value).toBe("cron");
});

it("ajan rutini: yalnız istemi alan Claude profilleri sunulur, klasör istenir, süre önerisi uzar", async () => {
  const def = (name: string, over = {}) => ({ name, label: name, available: true, first_prompt: false, plan_mode: false, ...over });
  useStore.setState({ profiles: [def("pwsh"), def("claude"), def("claude-surdur", { first_prompt: true }), def("claude-ilk", { first_prompt: true }),
    def("claude-duzenle-ilk", { first_prompt: true }), def("claude-plan-ilk", { first_prompt: true, plan_mode: true }), def("opencode-ilk", { first_prompt: true })] });
  render(createElement(Routines));
  await flush();
  fireEvent.click(screen.getByRole("button", { name: "Yeni rutin" }));
  set("Ad", "Özet");
  set("Tür", "agent");
  const options = [...(screen.getByLabelText("Profil") as HTMLSelectElement).options];
  expect(options.map((o) => [o.value, o.text])).toEqual([["claude-ilk", "Claude Code"], ["claude-duzenle-ilk", "Claude Code (dosyaları sormadan düzenler)"], ["claude-plan-ilk", "Claude Code (plan, dosya değiştirmez)"]]);
  expect((screen.getByLabelText("Zaman aşımı (sn)") as HTMLInputElement).value).toBe("1800");
  set("İstem", "günü özetle");
  await save();
  expect(screen.getByRole("alert").textContent).toBe("Ajanın çalışacağı klasörü seç");
  set("Çalışma dizini", "C:\\kod\\alfa");
  await save();
  expect(saved()[0]).toMatchObject({ action: "agent", profile: "claude-ilk", prompt: "günü özetle", cwd: "C:\\kod\\alfa", timeout_s: 1800 });
});

it("saati geçmiş tek seferlik rutini açmak onu hemen çalıştırmaz, yeni saat ister", async () => {
  const once = { id: "r-1", name: "Tek", schedule: "once", action: "command", command: "git", args: [], enabled: false, next_run_at: null, created_at: 1 };
  list = [{ ...once, run_at: Date.now() - 60_000 }];
  render(createElement(Routines));
  await flush();
  fireEvent.click(screen.getByRole("button", { name: "Aç: Tek" }));
  await flush();
  expect(saved()).toHaveLength(0);
  expect(screen.getByRole("alert").textContent).toBe("Çalışma zamanı geçmişte kalmış, ileri bir saat seç");
  const later = new Date(Date.now() + 86_400_000);
  set("Çalışma zamanı (yerel saat)", `${later.getFullYear()}-${String(later.getMonth() + 1).padStart(2, "0")}-${String(later.getDate()).padStart(2, "0")}T09:00`);
  await save();
  expect(saved()[0]).toMatchObject({ id: "r-1", enabled: true, schedule: "once" });
  expect(screen.queryByRole("alert")).toBeNull();
});

it("saati gelmemiş tek seferlik rutin tek tıkla açılır", async () => {
  list = [{ id: "r-1", name: "Tek", schedule: "once", action: "command", command: "git", args: [], enabled: false, next_run_at: null, created_at: 1, run_at: Date.now() + 3_600_000 }];
  render(createElement(Routines));
  await flush();
  fireEvent.click(screen.getByRole("button", { name: "Aç: Tek" }));
  await flush();
  expect(saved()).toEqual([{ id: "r-1", enabled: true }]);
});

it("birden çok hesap varsa rutinin hesabı seçilir; silinmiş hesap söylenir, varsayılana dönülebilir", async () => {
  const hesap = (id: string, label: string, tool = "claude") => ({ id, label, tool, order: 0 });
  useStore.setState({
    profiles: [{ name: "claude-ilk", label: "claude-ilk", command: "claude" }] as never,
    accounts: [hesap("ana", "Ana"), hesap("iki", "İkinci"), hesap("cx", "Codex hesabı", "codex")] as never,
  });
  const ajan = { id: "r-1", name: "Özet", schedule: "interval", interval_s: 3600, action: "agent", profile: "claude-ilk", prompt: "özetle",
    cwd: "C:\\kod", args: [], enabled: true, next_run_at: 1, created_at: 1 };
  list = [{ ...ajan, account_id: "silinen" }];
  render(createElement(Routines));
  await flush();
  fireEvent.click(screen.getByRole("button", { name: "Düzenle: Özet" }));
  const secenekler = () => [...screen.getByLabelText<HTMLSelectElement>("Hesap").options].map((o) => o.text);
  expect(secenekler()).toEqual(["Varsayılan hesap", "Silinmiş hesap (başka birini seç)", "Ana", "İkinci"]);
  set("Hesap", "iki");
  await save();
  expect(saved()[0]).toMatchObject({ id: "r-1", account_id: "iki" });
  fireEvent.click(screen.getByRole("button", { name: "Düzenle: Özet" }));
  set("Hesap", "");
  await save();
  expect(saved()[1]).toMatchObject({ account_id: null });
});

it("kaydedilmemiş form sayfadan çıkınca ya da başka rutine geçince kaybolmaz; vazgeçince silinir", async () => {
  const rutin = (id: string, name: string) => ({ id, name, schedule: "interval", interval_s: 3600, action: "command", command: "git", args: [], enabled: true, next_run_at: 1, created_at: 1 });
  list = [rutin("r-1", "Bir"), rutin("r-2", "İki")];
  const deger = (label: string) => (screen.getByLabelText(label) as HTMLInputElement).value;
  const first = render(createElement(Routines));
  await flush();
  fireEvent.click(screen.getByRole("button", { name: "Yeni rutin" }));
  set("Ad", "Uzun iş");
  set("Komut", "python");
  fireEvent.click(screen.getByRole("button", { name: "Düzenle: Bir" }));
  expect(deger("Ad")).toBe("Bir");
  set("Açıklama", "yarım kaldı");
  first.unmount();

  render(createElement(Routines));
  await flush();
  expect([deger("Ad"), deger("Açıklama")]).toEqual(["Bir", "yarım kaldı"]);
  fireEvent.click(screen.getByRole("button", { name: "Vazgeç" }));
  fireEvent.click(screen.getByRole("button", { name: "Düzenle: Bir" }));
  expect(deger("Açıklama")).toBe("");
  fireEvent.click(screen.getByRole("button", { name: "Yeni rutin" }));
  expect([deger("Ad"), deger("Komut")]).toEqual(["Uzun iş", "python"]);
  await save();
  expect(saved()[0]).toMatchObject({ name: "Uzun iş", command: "python" });
  fireEvent.click(screen.getByRole("button", { name: "Yeni rutin" }));
  expect(deger("Ad")).toBe("");
});

it("dokunulmamış form sayfaya dönünce kendiliğinden açılmaz", async () => {
  const first = render(createElement(Routines));
  await flush();
  fireEvent.click(screen.getByRole("button", { name: "Yeni rutin" }));
  first.unmount();
  render(createElement(Routines));
  await flush();
  expect(screen.queryByRole("button", { name: "Kaydet" })).toBeNull();
});

it("düzenleme formu açıkken listeden kapatılan rutin, form kaydedilince yeniden açılmaz; yazılan metin kalır", async () => {
  const r = { id: "r1", name: "A", description: "", schedule: "cron", interval_s: null, cron: "0 9 * * *", run_at: null, action: "command", command: "git", args: [], profile: null, prompt: null, cwd: null, timeout_s: 60, enabled: true, failure_count: 0, max_failures: 3, next_run_at: null, last_run_at: null, last_status: null, last_error: null, running: false, created_at: 1, updated_at: 2 };
  list = [r];
  render(createElement(Routines));
  await flush();
  fireEvent.click(screen.getByRole("button", { name: "Düzenle: A" }));
  set("Ad", "Yeni ad");
  list = [{ ...r, enabled: false }];
  fireEvent.click(screen.getByRole("button", { name: "Kapat: A" }));
  await flush();
  expect((screen.getByLabelText("Ad") as HTMLInputElement).value).toBe("Yeni ad");
  await save();
  expect(saved().at(-1)).toMatchObject({ id: "r1", name: "Yeni ad", enabled: false });
});

it("kayıt sürerken açılan başka rutinin formu, ilk kayıt bitince kapanmaz", async () => {
  const r = { id: "r1", name: "A", description: "", schedule: "cron", interval_s: null, cron: "0 9 * * *", run_at: null, action: "command", command: "git", args: [], profile: null, prompt: null, cwd: null, timeout_s: 60, enabled: true, failure_count: 0, max_failures: 3, next_run_at: null, last_run_at: null, last_status: null, last_error: null, running: false, created_at: 1, updated_at: 2 };
  list = [r, { ...r, id: "r2", name: "B", updated_at: 1 }];
  let done: (v: unknown) => void = () => undefined;
  m.request.mockImplementation((cmd: string) => cmd === "routines.update" ? new Promise((ok) => { done = ok; }) : Promise.resolve({ routines: list, kill_switch: false }));
  render(createElement(Routines));
  await flush();
  fireEvent.click(screen.getByRole("button", { name: "Düzenle: A" }));
  fireEvent.click(screen.getByRole("button", { name: "Kaydet" }));
  fireEvent.click(screen.getByRole("button", { name: "Düzenle: B" }));
  await act(async () => done({}));
  expect((screen.getByLabelText("Ad") as HTMLInputElement).value).toBe("B");
});

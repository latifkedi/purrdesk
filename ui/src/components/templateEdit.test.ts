// @vitest-environment jsdom
// Şablon penceresi: kendi şablonun yerinde düzenlenir, hazır şablon kopyalanır.
import { createElement } from "react";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { client } from "../app/connection";
import type { LaunchTemplate, ProfileSummary } from "../lib/protocol.gen";
import { TemplateManagerBody } from "./Templates";

const prof = (name: string, over = {}): ProfileSummary => ({ name, label: name, available: true, first_prompt: false, plan_mode: false, ...over });
const profiles = [prof("pwsh"), prof("claude-ilk", { first_prompt: true }), prof("claude-plan-ilk", { first_prompt: true, plan_mode: true })];
const items: LaunchTemplate[] = [
  { id: "hazir", label: "Gözden geçir", profile: "claude-plan-ilk", where: "project", prompt: "incele", role: "incele", builtin: true },
  { id: "u-1", label: "Benimki", profile: "claude-ilk", where: "chief", prompt: "başla", role: null, builtin: false },
];
const sent = () => vi.mocked(client.request).mock.calls.map((c) => [c[0], c[1]]);
const field = (label: string) => (screen.getByLabelText(label) as HTMLInputElement).value;
const click = (name: string) => act(async () => { fireEvent.click(screen.getByRole("button", { name })); });

beforeEach(() => {
  vi.spyOn(client, "request").mockResolvedValue({ items } as never);
  render(createElement(TemplateManagerBody, { items, profiles, onClose: () => undefined }));
});
const ac = () => render(createElement(TemplateManagerBody, { items, profiles, onClose: () => undefined }));
afterEach(async () => {
  cleanup(); ac(); // yarım form bellekte kalır: sonraki teste geçmesin
  const vazgec = screen.queryByRole("button", { name: "Vazgeç" });
  if (vazgec) fireEvent.click(vazgec);
  fireEvent.change(screen.getByLabelText("Şablon adı"), { target: { value: "" } });
  cleanup(); vi.restoreAllMocks();
});

it("yeni şablon istemi alan profille başlar", () => {
  expect(field("Şablon profili")).toBe("claude-ilk");
  expect((screen.getByLabelText("İlk mesaj") as HTMLTextAreaElement).disabled).toBe(false);
});

it("kendi şablonun aynı kimlikle kaydedilir; vazgeçince form boşalır", async () => {
  await click("Benimki şablonunu düzenle");
  expect([field("Şablon adı"), field("Şablon yeri"), field("İlk mesaj")]).toEqual(["Benimki", "chief", "başla"]);
  await click("Vazgeç");
  expect(field("Şablon adı")).toBe("");
  await click("Benimki şablonunu düzenle");
  fireEvent.change(screen.getByLabelText("İlk mesaj"), { target: { value: "yeni istem" } });
  await click("Kaydet");
  expect(sent()).toEqual([["template.save", { id: "u-1", label: "Benimki", profile: "claude-ilk", where: "chief", prompt: "yeni istem", role: null }]]);
  expect(screen.getByRole("button", { name: "Ekle" })).toBeTruthy();
});

it("hazır şablon kopyalanır: kimliksiz, yani yeni kayıt olarak gider", async () => {
  await click("Gözden geçir şablonunu kopyala");
  await click("Ekle");
  expect(sent()).toEqual([["template.save", { label: "Gözden geçir", profile: "claude-plan-ilk", where: "project", prompt: "incele", role: "incele" }]]);
});

it("düzenlenen şablon silinince form yeni şablona döner", async () => {
  await click("Benimki şablonunu düzenle");
  await click("Benimki şablonunu sil");
  expect(screen.getByRole("button", { name: "Ekle" })).toBeTruthy();
  expect(field("Şablon adı")).toBe("");
});

it("yarım kalan form pencere kapanıp açılınca durur; vazgeçince gider", async () => {
  await click("Benimki şablonunu düzenle");
  fireEvent.change(screen.getByLabelText("İlk mesaj"), { target: { value: "uzun yeni istem" } });
  cleanup();
  ac();
  expect([field("Şablon adı"), field("İlk mesaj")]).toEqual(["Benimki", "uzun yeni istem"]);
  await click("Kaydet");
  expect(sent()[0][1]).toMatchObject({ id: "u-1", prompt: "uzun yeni istem" });
  cleanup();
  ac();
  expect([field("Şablon adı"), field("İlk mesaj")]).toEqual(["", ""]);
});

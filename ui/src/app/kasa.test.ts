// W2-H kasa eylemleri: ana parola depoya/duruma girmez, hata metni sınırlı, yardımcı biçimleyiciler.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { KasaSetupForm, validateKasaSetup } from "../views/settings/KasaSection";

const request = vi.fn();
vi.mock("./connection", () => ({ client: { request: (...a: unknown[]) => request(...a) } }));

import {
  KasaCancelled, cleanPath, fileLabel, importSummary, kasaApprove, kasaCopy, kasaErrorText, kasaImport, kasaList,
  kasaSettings, kasaUnlock, locksAtText, settingsTarget,
} from "./actions/kasaActions";
import { applyEvent, emptyServerData, useStore } from "../lib/store";
import { kasaGirdiText } from "../metin/kasa";
import { ControlError } from "../lib/socket";
import type { KasaStatus } from "../lib/protocol.gen";

const SAHTE = "sahte-ana-parola-🔑-Ğ";
const st: KasaStatus = {
  exists: true, unlocked: true, entry_count: 3, remembered: false, idle_minutes: 15, clipboard_seconds: 20,
  locks_at: 1_000_000, retry_after_ms: 0, recovered: false, rollback: false, source_pending: false,
};

describe("kasa eylemleri", () => {
  beforeEach(() => {
    request.mockReset();
    useStore.setState({ kasa: null });
  });

  it("açma isteği parolayı yalnız istek gövdesinde yollar, depoya yalnız durum yazar", async () => {
    request.mockResolvedValueOnce(st);
    await kasaUnlock(SAHTE, false);
    expect(request).toHaveBeenCalledWith("kasa.unlock", { password: SAHTE, remember: false });
    expect(useStore.getState().kasa).toEqual(st);
    expect(JSON.stringify(useStore.getState())).not.toContain(SAHTE);
  });

  it("kopyalama yanıtı şifre taşımaz, yalnız meta; kabuk onay belirteci isteğe eklenir (denetim 1 K1)", async () => {
    const invoke = vi.fn().mockResolvedValue("kabuk-belirteci-0123456789");
    vi.stubGlobal("__TAURI_INTERNALS__", { invoke });
    try {
      request.mockResolvedValueOnce({ field: "password", site: "ornek.com", clear_after_s: 20 });
      const res = await kasaCopy("ab12", "password");
      expect(invoke).toHaveBeenCalledWith("kasa_onay", { action: "copy", target: "ab12:password", label: "" });
      expect(request).toHaveBeenCalledWith("kasa.copy", { id: "ab12", field: "password", grant: "kabuk-belirteci-0123456789" });
      expect(Object.keys(res).sort()).toEqual(["clear_after_s", "field", "site"]);
      request.mockResolvedValueOnce(st);
      await kasaSettings(30, 45);
      expect(invoke).toHaveBeenLastCalledWith("kasa_onay", expect.objectContaining({ action: "settings", target: "30:45" }));
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it("kabuk yoksa ya da kullanıcı iptal ederse hassas komut daemon'a hiç gitmez", async () => {
    await expect(kasaApprove("ornek.com")).rejects.toMatchObject({ code: "confirm_required" });
    expect(request).not.toHaveBeenCalled();
    vi.stubGlobal("__TAURI_INTERNALS__", { invoke: vi.fn().mockResolvedValue(null) });
    try {
      const err = await kasaCopy("ab12", "password").catch((e: unknown) => e);
      expect(err).toBeInstanceOf(KasaCancelled);
      expect(kasaErrorText(err, "Kopyalanamadı")).toBe("");
      vi.stubGlobal("__TAURI_INTERNALS__", { invoke: vi.fn().mockRejectedValue("Masa penceresi önde değil") });
      await expect(kasaCopy("ab12", "password")).rejects.toMatchObject({ code: "confirm_required", message: "Masa penceresi önde değil" });
      expect(request).not.toHaveBeenCalled();
    } finally {
      vi.unstubAllGlobals();
    }
    expect(settingsTarget(15, null)).toBe("15:-");
  });

  it("O4: liste sessiz kabuk belirteci, içe aktarım yola bağlı onay ister; kabuksuz daemon'a gitmez", async () => {
    await expect(kasaList("")).rejects.toMatchObject({ code: "confirm_required" });
    await expect(kasaImport("C:\\İndir\\bw.json")).rejects.toMatchObject({ code: "confirm_required" });
    expect(request).not.toHaveBeenCalled();
    const invoke = vi.fn().mockResolvedValue("kabuk-belirteci-0123456789");
    vi.stubGlobal("__TAURI_INTERNALS__", { invoke });
    try {
      request.mockResolvedValueOnce({ entries: [], total: 0, approvals: [] });
      await kasaList("ör");
      expect(invoke).toHaveBeenLastCalledWith("kasa_onay", { action: "list", target: "", label: "" });
      expect(request).toHaveBeenLastCalledWith("kasa.list", { query: "ör", limit: 1000, grant: "kabuk-belirteci-0123456789" });
      const yol = "D:\\Yedek klasörü\\İndirilenler\\bw dışa aktarım.json";
      request.mockResolvedValueOnce({ added: 0, duplicates: 0, skipped_non_login: 0, skipped_invalid: 0, total: 0, can_delete_source: true });
      await kasaImport(yol);
      expect(invoke).toHaveBeenLastCalledWith("kasa_onay", { action: "import", target: yol, label: "bw dışa aktarım.json" });
      expect(request).toHaveBeenLastCalledWith("kasa.import", { path: yol, format: "auto", grant: "kabuk-belirteci-0123456789" });
      request.mockResolvedValueOnce({
        added: 1, duplicates: 0, skipped_non_login: 0, skipped_invalid: 0, total: 1,
        can_delete_source: true, detected_format: "bitwarden_encrypted_json", secure_delete_hint: "Dosyayı güvenli sil",
      });
      await kasaImport(yol, "disa-aktarim-parolasi");
      expect(request).toHaveBeenLastCalledWith("kasa.import", {
        path: yol, format: "auto", export_password: "disa-aktarim-parolasi", grant: "kabuk-belirteci-0123456789",
      });
      expect(JSON.stringify(useStore.getState())).not.toContain("disa-aktarim-parolasi");
    } finally {
      vi.unstubAllGlobals();
    }
    expect(fileLabel("C:/a/b.csv")).toBe("b.csv");
    expect(fileLabel("tek.json")).toBe("tek.json");
  });

  it("kasa.changed olayı durumu günceller", () => {
    const s = applyEvent(emptyServerData(), "kasa.changed", { ...st, unlocked: false, entry_count: null });
    expect(s.kasa?.unlocked).toBe(false);
  });

  it("hata metni: kilitli, bağlantı ve uzunluk sınırı", () => {
    expect(kasaErrorText(new ControlError("locked", "x"), "y")).toBe("Kasa kilitli; yeniden açın.");
    expect(kasaErrorText(new ControlError("timeout", ""), "y")).toBe("Daemon'a ulaşılamadı.");
    expect(kasaErrorText(new ControlError("bad_request", "a".repeat(500)), "y")).toHaveLength(200);
    expect(kasaErrorText(new Error(SAHTE), "Kasa açılamadı")).toBe("Kasa açılamadı");
  });

  it("saha(c): girdi koruması reddi nedeni TR/EN sade metne çevrilir (tarayıcı doldurmada düz metin hata da)", () => {
    const kanca = "[kasa-girdi:kanca] Kasa girdi koruması kurulamadı (Windows hata kodu 0x80070005): ...";
    expect(kasaGirdiText(kanca, "tr")).toContain("antivirüs");
    expect(kasaGirdiText(kanca, "tr")).toContain("0x80070005");
    expect(kasaGirdiText(kanca, "en")).toContain("antivirus");
    expect(kasaGirdiText("[kasa-girdi:enjekte] x", "en")).toContain("on-screen keyboard");
    expect(kasaGirdiText("[kasa-girdi:rdp] x", "tr")).toContain("Uzak masaüstü");
    expect(kasaGirdiText("[kasa-girdi:yok] x", "tr")).toContain("fare ya da klavye");
    expect(kasaGirdiText("başka hata", "tr")).toBeNull();
    // Tarayıcı doldurma yolu: invoke düz metin fırlatır; önceden genel "Form doldurulamadı" olurdu.
    expect(kasaErrorText("[kasa-girdi:enjekte] x", "Form doldurulamadı.")).not.toBe("Form doldurulamadı.");
    expect(kasaErrorText(new ControlError("confirm_required", "[kasa-girdi:rdp] x"), "y")).toMatch(/RDP/);
    expect(kasaErrorText("başka", "Form doldurulamadı.")).toBe("Form doldurulamadı.");
  });

  it("biçimleyiciler", () => {
    expect(locksAtText(null, 0)).toBe("");
    expect(locksAtText(10 * 60000, 0)).toBe("10 dk sonra kilitlenir");
    expect(locksAtText(30000, 0)).toBe("1 dk içinde kilitlenir");
    expect(importSummary({ added: 2, duplicates: 1, skipped_non_login: 0, skipped_invalid: 3, total: 6, can_delete_source: true }))
      .toBe("2 yeni kayıt · 1 yinelenen atlandı · 3 eksik/geçersiz atlandı");
    expect(cleanPath('  "C:\\İndir\\bw dışa.json" ')).toBe("C:\\İndir\\bw dışa.json");
  });
});

describe("arkadas-hata(4): Kasa kurulum formu etiket, placeholder ve doğrulama", () => {
  const runner = { busy: false, error: "", note: "", setNote: () => {}, run: async () => true };

  it("validateKasaSetup 8 karakter altı ve uyumsuz parolada satır içi hata döner, geçerliyken temiz", () => {
    expect(validateKasaSetup("", "")).toEqual({ valid: false, error: "" });
    expect(validateKasaSetup("kisa123", "")).toEqual({ valid: false, error: "Ana parola en az 8 karakter olmalı." });
    expect(validateKasaSetup("uzunparola", "baska1234")).toEqual({ valid: false, error: "Parolalar aynı değil." });
    expect(validateKasaSetup("uzunparola", "")).toEqual({ valid: false, error: "" });
    expect(validateKasaSetup("uzunparola", "uzunparola")).toEqual({ valid: true, error: "" });
  });

  it("KasaSetupForm görünür etiket, placeholder, type=password, pasif Kur düğmesi ve satır içi hata çizer", () => {
    const emptyHtml = renderToStaticMarkup(createElement(KasaSetupForm, { r: runner }));
    expect(emptyHtml).toContain("<label");
    expect(emptyHtml).toContain("Ana parola</label>");
    expect(emptyHtml).toContain("Ana parola (tekrar)</label>");
    expect(emptyHtml).toContain('placeholder="Ana parola"');
    expect(emptyHtml).toContain('placeholder="Ana parola (tekrar)"');
    expect(emptyHtml).toContain('type="password"');
    expect(emptyHtml).toMatch(/<button[^>]*disabled=""[^>]*>Kur<\/button>/);

    const shortHtml = renderToStaticMarkup(createElement(KasaSetupForm, { r: runner, initialPw: "1234567" }));
    expect(shortHtml).toContain("Ana parola en az 8 karakter olmalı.");
    expect(shortHtml).toContain('role="alert"');

    const mismatchHtml = renderToStaticMarkup(createElement(KasaSetupForm, { r: runner, initialPw: "12345678", initialPw2: "87654321" }));
    expect(mismatchHtml).toContain("Parolalar aynı değil.");

    const okHtml = renderToStaticMarkup(createElement(KasaSetupForm, { r: runner, initialPw: "12345678", initialPw2: "12345678" }));
    expect(okHtml).not.toContain('role="alert"');
    expect(okHtml).not.toMatch(/<button[^>]*disabled=""[^>]*>Kur<\/button>/);
  });
});

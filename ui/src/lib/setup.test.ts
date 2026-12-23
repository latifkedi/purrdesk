import { readFileSync } from "node:fs";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import type { SetupStatus, SetupToolStatus, VaultInspectResult } from "./protocol.gen";
import {
  applyProgress, canAdvanceWizard, codeMissing, defaultSelection, initialWizardDraft, installLabel, isPresent,
  mergeRpcStatus, missingTools, nextWizardStep, phaseText, prevWizardStep, selectedTargets,
  SETUP_CODE_SKIP_KEY, SETUP_DISMISSED_KEY, shouldAutoOpen, shouldStartInWizard, stepIndex,
  toolText, vaultMissing, vaultModeNotice, WIZARD_STEPS,
} from "./setup";
import { applyEvent, emptyServerData } from "./store";
import { SetupWizard } from "../components/SetupWizard";
import { kurulumCopy } from "../metin/kurulum";

const tool = (target: "claude" | "agy", state: SetupToolStatus["state"], version: string | null = null): SetupToolStatus =>
  ({ target, state, version, path: null, note: null, manual_url: "https://example.test" });
const status = (c: SetupToolStatus["state"], a: SetupToolStatus["state"], extra: Partial<SetupStatus> = {}): SetupStatus =>
  ({ tools: [tool("claude", c, c === "yok" ? null : "2.1.0"), tool("agy", a)], busy: null, last: [], ...extra });

describe("ilk açılış kurulumu", () => {
  it("yalnız eksik varsa ve daha önce kapatılmadıysa kendiliğinden açılır", () => {
    expect(shouldAutoOpen(status("yok", "kurulu"), {})).toBe(true);
    expect(shouldAutoOpen(status("kurulu", "kurulu"), {})).toBe(false);
    expect(shouldAutoOpen(status("yok", "kurulu"), {}, true)).toBe(false); // terminalde çalışan kullanıcının önüne çıkmaz
    expect(shouldAutoOpen(status("eski", "kurulu"), {})).toBe(false); // eski sürüm ekranı açmaz
    expect(shouldAutoOpen(status("yok", "yok"), { [SETUP_DISMISSED_KEY]: true })).toBe(false);
    expect(shouldAutoOpen(status("yok", "yok", { busy: "agy" }), {})).toBe(false);
    expect(shouldAutoOpen(null, {})).toBe(false);
    expect(missingTools(status("yok", "yok")).map((t) => t.target)).toEqual(["claude", "agy"]);
  });

  it("kutular: kurulu olmayanlar işaretli, kurulu olan kurulum listesine girmez", () => {
    const st = status("kurulu", "yok");
    expect(defaultSelection(st)).toEqual({ claude: false, agy: true });
    expect(selectedTargets({ claude: true, agy: true }, st)).toEqual(["agy"]);
    expect(selectedTargets({ claude: false, agy: false }, st)).toEqual([]);
    expect(defaultSelection(status("eski", "yok")).claude).toBe(true);
  });

  it("ilerleme olayı son durumu ve meşgul hedefi günceller", () => {
    let st = applyProgress(status("yok", "yok"), { target: "claude", phase: "kuruluyor", message: "Kuruluyor (resmi betik)" });
    expect(st?.busy).toBe("claude");
    st = applyProgress(st, { target: "claude", phase: "kuruluyor", message: "x" });
    expect(st?.last).toHaveLength(1); // aynı hedef tek satır
    st = applyProgress(st, { target: "claude", phase: "atlandi-ag", message: null });
    expect(st?.busy).toBeNull();
    expect(installLabel(st, ["claude"])).toBe("Tekrar dene");
    expect(installLabel(st, ["agy"])).toBe("Kur");
    expect(applyProgress(null, { target: "agy", phase: "bitti", message: null })).toBeNull();
  });

  it("başka hedef sürerken bitiş olayı onun meşgul bayrağını silmez", () => {
    const st = applyProgress(status("yok", "yok", { busy: "agy" }), { target: "claude", phase: "hata", message: "x" });
    expect(st?.busy).toBe("agy");
  });

  it("metinler Türkçe", () => {
    expect(toolText(tool("claude", "kurulu", "2.1.0"))).toBe("Kurulu · 2.1.0");
    expect(toolText(tool("claude", "eski", "1.0.0"))).toContain("güncellenecek");
    expect(toolText(tool("agy", "yok"))).toBe("Yok");
    expect(toolText(tool("claude", "dogrulanamadi"))).toContain("Doğrulanamadı");
  });

  it("denetim2: doğrulanamayan araç 'var' sayılır, varsayılan seçilmez (yeniden kurma döngüsü yok)", () => {
    expect(isPresent(tool("claude", "dogrulanamadi")) && isPresent(tool("agy", "kurulu"))).toBe(true);
    expect(isPresent(tool("agy", "yok")) || isPresent(tool("agy", "eski"))).toBe(false);
    expect(defaultSelection(status("dogrulanamadi", "yok"))).toEqual({ claude: false, agy: true });
    expect(status("dogrulanamadi", "kurulu").tools.every(isPresent)).toBe(true);
    expect(phaseText({ target: "agy", phase: "atlandi-ag", message: null })).toBe("Ağ yok, atlandı");
    expect(phaseText(undefined)).toBeNull();
  });

  it("daemon ilerleme kodu seçili dilde çevrilir; bilinmeyen kodda ham ileti kalır", () => {
    expect(phaseText({ target: "claude", phase: "hata", message: "Türkçe yedek", message_code: "blocked" }, "en"))
      .toBe("Antivirus or permissions blocked installation. Use the manual install link.");
    expect(phaseText({ target: "claude", phase: "kuruluyor", message_code: "installing", message_params: { name: "npm" } }, "en"))
      .toBe("Installing (npm)");
    expect(phaseText({ target: "claude", phase: "hata", message: "Bilinmeyen ham ileti", message_code: "yeni_kod" }, "en"))
      .toBe("Bilinmeyen ham ileti");
  });

  it("vault hata kodu ve OneDrive uyarısı iki dilli üretilir; bilinmeyen kod ham metni gösterir", async () => {
    const mod = await import("../metin/setup");
    expect(mod.setupErrorText("path_not_absolute", { what: "Vault" }, "ham", "en"))
      .toBe("Vault must be a full path (e.g. D:/Notes/Vault)");
    expect(mod.setupErrorText("code_not_writable", { path: "D:/Kod", error: "Erişim engellendi" }, "ham", "en"))
      .toBe("The code folder is not writable: D:/Kod (Erişim engellendi)");
    expect(mod.setupErrorText("path_not_absolute", { what: "Vault" }, "ham", "tr"))
      .toContain("tam yol olmalı");
    expect(mod.setupErrorText("bilinmeyen", null, "ham ileti", "en")).toBe("ham ileti");
    expect(mod.setupOnedriveWarning("onedrive_warning", null, "ham", "en")).toContain("OneDrive");
    expect(mod.setupToolNote("outdated", null, "ham", "en")).toBe("Old version: Install runs `claude update`.");
  });

  it("depo: setup.progress olayı setup durumuna işlenir", () => {
    const s0 = { ...emptyServerData(), setup: status("yok", "yok") };
    const s1 = applyEvent(s0, "setup.progress", { target: "agy", phase: "bitti", message: "Kuruldu" });
    expect(s1.setup?.last?.[0]).toMatchObject({ target: "agy", phase: "bitti" });
  });
});

describe("RPC yanıtı olaydan eskiyse", () => {
  it("busy ve son ilerleme olaylardan kalır, araç listesi yanıttan gelir", () => {
    const current = status("yok", "yok", { busy: null, last: [{ target: "agy", phase: "bitti", message: "Kuruldu" }] });
    const stale = status("kurulu", "yok", { busy: "agy", last: [{ target: "agy", phase: "kuruluyor", message: null }] });
    const out = mergeRpcStatus(current, stale);
    expect(out.busy).toBeNull();
    expect(out.last?.[0]?.phase).toBe("bitti");
    expect(out.tools[0]?.state).toBe("kurulu");
    expect(mergeRpcStatus(null, stale)).toBe(stale);
  });
});

describe("vault/yapılandırma uyarısı", () => {
  const cfg = (vault_ok: boolean) => ({ vault_root: "C:/x", vault_ok, code_root: "C:/c", code_ok: true, accounts: 0, local_file: false, restart_needed: false });
  it("vault yoksa araçlar tamam olsa ve ekran daha önce kapatılmış olsa bile açılır", () => {
    const st = status("kurulu", "kurulu", { config: cfg(false) });
    expect(vaultMissing(st)).toBe(true);
    expect(shouldAutoOpen(st, { [SETUP_DISMISSED_KEY]: true })).toBe(true);
    expect(shouldAutoOpen({ ...st, busy: "agy" }, {})).toBe(false);
  });
  it("vault varsa ya da eski daemon config göndermiyorsa uyarı yok", () => {
    expect(vaultMissing(status("kurulu", "kurulu", { config: cfg(true) }))).toBe(false);
    expect(vaultMissing(status("kurulu", "kurulu"))).toBe(false);
    expect(vaultMissing(null)).toBe(false);
  });
});

describe("kod klasörü eksik (DÜŞÜK-4)", () => {
  const cfg = (code_ok: boolean) => ({ vault_root: "C:/x", vault_ok: true, code_root: "C:/c", code_ok, accounts: 0, local_file: false, restart_needed: false });
  it("code_ok=false iken pencere açılır, vault tamamsa vaultMissing false", () => {
    const st = status("kurulu", "kurulu", { config: cfg(false) });
    expect(codeMissing(st)).toBe(true);
    expect(vaultMissing(st)).toBe(false);
    expect(shouldAutoOpen(st, { [SETUP_DISMISSED_KEY]: true })).toBe(true);
    expect(shouldAutoOpen({ ...st, busy: "agy" }, {})).toBe(false);
    expect(shouldAutoOpen(status("kurulu", "kurulu", { config: cfg(true) }), {})).toBe(false);
    expect(codeMissing(null)).toBe(false);
  });
});

describe("kod klasörü uyarısını atla (paket D, pano: 'atla seçeneği sonraki iş')", () => {
  const cfg = (code_ok: boolean, code_root = "C:/c") => ({ vault_root: "C:/x", vault_ok: true, code_root, code_ok, accounts: 0, local_file: true, restart_needed: false });
  it("o yol için atlandıysa açılmaz; yol değişirse yine açılır; araç kapatması kod uyarısını susturmaz", () => {
    const st = status("kurulu", "kurulu", { config: cfg(false) });
    expect(shouldAutoOpen(st, { [SETUP_CODE_SKIP_KEY]: "C:/c" })).toBe(false);
    expect(shouldAutoOpen(status("kurulu", "kurulu", { config: cfg(false, "D:/kod") }), { [SETUP_CODE_SKIP_KEY]: "C:/c" })).toBe(true);
    expect(shouldAutoOpen(st, { [SETUP_DISMISSED_KEY]: true })).toBe(true);
    expect(shouldAutoOpen(status("yok", "kurulu", { config: cfg(false) }), { [SETUP_CODE_SKIP_KEY]: "C:/c" })).toBe(true); // araç eksik, kapatılmamış
  });
  it("vault yoksa atlama işe yaramaz", () => {
    const st = status("kurulu", "kurulu", { config: { ...cfg(false), vault_ok: false } });
    expect(shouldAutoOpen(st, { [SETUP_CODE_SKIP_KEY]: "C:/c", [SETUP_DISMISSED_KEY]: true })).toBe(true);
  });
});

describe("U3: 6 adımlı sihirbaz durum makinesi ve doğrulamalar", () => {
  it("6 adım ileri/geri sırayla geçer", () => {
    expect(WIZARD_STEPS.map((s) => s.id)).toEqual(["dil", "hitap", "vault", "kod", "araclar", "profil"]);
    expect(stepIndex("dil")).toBe(0);
    expect(prevWizardStep("dil")).toBeNull();
    expect(nextWizardStep("dil")).toBe("hitap");
    expect(nextWizardStep("hitap")).toBe("vault");
    expect(nextWizardStep("vault")).toBe("kod");
    expect(nextWizardStep("kod")).toBe("araclar");
    expect(nextWizardStep("araclar")).toBe("profil");
    expect(nextWizardStep("profil")).toBeNull();
    expect(prevWizardStep("profil")).toBe("araclar");
  });

  it("vault adımında kip doğrulaması ve tanınmayan doluda alt klasör onayı zorunlu", () => {
    const base = { ...initialWizardDraft(), step: "vault" as const, vaultPath: "D:/Notlarim/Vault" };
    // İnceleme yapılmadan ilerlenemez
    expect(canAdvanceWizard(base)).toBe(false);

    // Boş yazılabilir klasör -> ilerlenir
    const bos: VaultInspectResult = { path: "D:/Notlarim/Vault", mode: "yeni_iskelet", can_write: true };
    expect(canAdvanceWizard({ ...base, inspection: bos })).toBe(true);

    // Salt okunur boş klasör -> ilerlenemez
    const ro: VaultInspectResult = { path: "D:/Notlarim/Vault", mode: "yeni_iskelet", can_write: false };
    expect(canAdvanceWizard({ ...base, inspection: ro })).toBe(false);
    expect(vaultModeNotice(ro, false)?.tone).toBe("error");

    // Mevcut tanınan vault -> ilerlenir ve "tek dosya değiştirilmeyecek" yazar
    const mevcut: VaultInspectResult = { path: "D:/Notlarim/Vault", mode: "taninan_vault", can_write: true, has_skills: true };
    expect(canAdvanceWizard({ ...base, inspection: mevcut })).toBe(true);
    expect(vaultModeNotice(mevcut, false)?.title).toContain("tek dosya değiştirilmeyecek");

    // Tanınmayan dolu klasör -> onay olmadan ilerlenemez, onayla ilerlenir
    const dolu: VaultInspectResult = {
      path: "D:/Belgelerim", mode: "taninmayan_dolu", can_write: false, file_count: 5, subfolder_suggested: "Masa-vault",
    };
    expect(canAdvanceWizard({ ...base, inspection: dolu, useSubfolder: false })).toBe(false);
    expect(vaultModeNotice(dolu, false)?.detail).toContain("Masa-vault");
    expect(canAdvanceWizard({ ...base, inspection: dolu, useSubfolder: true })).toBe(true);
    expect(vaultModeNotice(dolu, true)?.tone).toBe("ok");
  });

  it("sihirbaz iki kez açıldığında temiz başlangıç taslağı üretir ve vault eksikse sihirbazda başlar", () => {
    const first = initialWizardDraft({
      current_step: "tamam",
      lang: "tr",
      user_name: "Deniz",
      vault_root: "D:/Notlarim/Vault",
      code_root: "D:/Kod",
      selected_tools: ["claude"],
      skill_profile: "web",
      completed: true,
    });
    const second = initialWizardDraft({
      current_step: "tamam",
      lang: "tr",
      user_name: "Deniz",
      vault_root: "D:/Notlarim/Vault",
      code_root: "D:/Kod",
      selected_tools: ["claude"],
      skill_profile: "web",
      completed: true,
    });
    expect(first).toEqual(second);
    expect(first.step).toBe("dil");
    expect(first.inspection).toBeNull();
    expect(first.useSubfolder).toBe(false);
    expect(first.linkInstructions).toBe(false); // genel talimat dosyalarına yazmak açık onay ister
    expect(first.agentIsolation).toBe(true); // karar 23:00: önerilir; kutu uyarıyla görünür, kaldırılabilir

    const cfgMissing = { vault_root: "D:/yok", vault_ok: false, code_root: "D:/Kod", code_ok: true, accounts: 0, local_file: false, restart_needed: false };
    expect(shouldStartInWizard(status("kurulu", "kurulu", { config: cfgMissing }))).toBe(true);
    expect(shouldStartInWizard(status("kurulu", "kurulu", { config: { ...cfgMissing, restart_needed: true } }))).toBe(false);
    expect(shouldStartInWizard(status("kurulu", "kurulu", { config: { ...cfgMissing, vault_ok: true } }))).toBe(false);
  });

  it("SetupWizard SSR ile 6 adım başlığını ve ilk adımı temiz çizer", () => {
    const html = renderToStaticMarkup(
      createElement(SetupWizard, {
        status: status("eski", "yok"),
        onDismiss: () => {},
        onSwitchClassic: () => {},
        onCompleted: () => {},
      }),
    );
    expect(html).toContain('data-testid="kurulum-sihirbazi"');
    expect(html).toContain("1. Dil");
    expect(html).toContain("6. Skill profili");
    expect(html).toContain("Türkçe (TR)");
  });

  it("SetupWizard EN dilinde tüm 6 adımın başlıklarını ve eylem düğmelerini İngilizce çizer", () => {
    const steps = ["dil", "hitap", "vault", "kod", "araclar", "profil"] as const;
    for (const step of steps) {
      const html = renderToStaticMarkup(
        createElement(SetupWizard, {
          status: status("eski", "yok"),
          onDismiss: () => {},
          onSwitchClassic: () => {},
          onCompleted: () => {},
          initialStep: step,
          initialLang: "en",
        }),
      );
      expect(html).toContain("1. Language");
      expect(html).toContain("6. Skill profile");
      expect(html).toContain("Tool view");
      expect(html).toContain("Skip");
      expect(html).not.toContain("Adım ");
      expect(html).not.toContain("Araç görünümü");
      expect(html).not.toContain(">İleri<");
      expect(html).not.toContain(">Geri<");
      expect(html).not.toContain(">Atla<");
      expect(html).not.toContain(">Bitir<");
      if (step === "vault") expect(html).toContain("Check folder");
      if (step === "kod") expect(html).toContain("Find git projects");
      if (step === "araclar") {
        expect(html).toContain("Terminal only");
        expect(html).toContain("Manual install");
        expect(html).toContain("Obsidian (optional)");
      }
      if (step === "profil") {
        expect(html).toContain("Software");
        expect(html).toContain(">Set up<");
      }
    }
    const enNotice = vaultModeNotice({ path: "C:/v", mode: "yeni_iskelet", can_write: true, has_skills: false, is_onedrive: false }, false, "en");
    expect(enNotice?.title).toContain("Empty folder");
    expect(kurulumCopy("tr").baslik).toBe("İlk kurulum");
    expect(kurulumCopy("en").baslik).toBe("Initial setup");
  });

  it("SetupWizard 1-6. adımlarda, Templates ve KasaSection geçişlerinde restoreDialogFocus ref ile bağlıdır", () => {
    const wizardSrc = readFileSync(new URL("../components/SetupWizard.tsx", import.meta.url), "utf8");
    const rootRefMatches = wizardSrc.match(/<div\s+ref=\{rootRef\}\s+className="dialog-root"/g) ?? [];
    expect(rootRefMatches.length).toBe(2);
    expect(wizardSrc).not.toMatch(/<div\s+className="dialog-root"/);

    const tplSrc = readFileSync(new URL("../components/Templates.tsx", import.meta.url), "utf8");
    expect(tplSrc).toContain("restoreDialogFocus(bodyRef.current)");
    expect(tplSrc).toContain('ref={bodyRef} className="dialog-body stack"');

    const kasaSrc = readFileSync(new URL("../views/settings/KasaSection.tsx", import.meta.url), "utf8");
    expect(kasaSrc).toContain("restoreDialogFocus(sectionRef.current)");
    expect(kasaSrc).toContain('ref={sectionRef} className="box" aria-label={t("Kasa", "Password safe")}');
  });
});

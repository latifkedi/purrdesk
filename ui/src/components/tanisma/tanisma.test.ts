// v0.4 P3: Tanışma Sihirbazı UI saf mantık, TR+EN render, gizlilik/E4 rozetleri, tasarım token ve güvenlik testleri.
import { readFileSync } from "node:fs";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import type { TanismaCategory, TanismaGetResult, TanismaQuestion } from "../../lib/protocol.gen";
import { isAnyOverlayOpen, useStore } from "../../lib/store";
import { EN, tanismaCopy } from "../../metin/en";
import { TR } from "../../metin/tr";
import { SetupWizard } from "../SetupWizard";
import { TanismaNudge } from "../../onboarding/TanismaNudge";
import { DismissWarningContent, DismissWarningDialog } from "./DismissWarningDialog";
import { PreferencesSection } from "../../views/settings/PreferencesSection";
import { TanismaWizard } from "./TanismaWizard";
import {
  categoryProgressList,
  clampIndex,
  computeProgress,
  formatMultiAnswer,
  isTanismaResumable,
  mapIndexOnModeSwitch,
  MAX_ANSWER_BYTES,
  parseMultiAnswer,
  parseTanismaStatus,
  TANISMA_STATUS_KEY,
  toggleMultiOption,
  utf8ByteLength,
  visibleQuestions,
} from "./tanismaLogic";

const TR_JSON = JSON.parse(
  readFileSync(new URL("../../../../daemon/src/masa_daemon/setup/tanisma_sorulari.tr.json", import.meta.url), "utf8"),
) as { kategoriler: TanismaCategory[]; sorular: TanismaQuestion[] };

const EN_JSON = JSON.parse(
  readFileSync(new URL("../../../../daemon/src/masa_daemon/setup/tanisma_sorulari.en.json", import.meta.url), "utf8"),
) as { kategoriler: TanismaCategory[]; sorular: TanismaQuestion[] };

function makeData(lang: "tr" | "en", overrides: Partial<TanismaGetResult["state"]> = {}): TanismaGetResult {
  const src = lang === "en" ? EN_JSON : TR_JSON;
  return {
    state: {
      status: "baslamadi",
      lang,
      mode: "hizli",
      current_index: 0,
      answers: {},
      skipped: [],
      answered_count: 0,
      total_count: src.sorular.length,
      quick_count: src.sorular.filter((q) => q.hizli).length,
      vault_ready: true,
      vault_synced: false,
      profile_rel_path: lang === "en" ? "00-ozet/About me.md" : "00-ozet/Beni tanı.md",
      private_rel_path: "ozel/tanisma-cevaplari.md",
      profile_protected: false,
      updated_at: null,
      completed_at: null,
      dismissed_at: null,
      ...overrides,
    },
    categories: src.kategoriler,
    questions: src.sorular,
    profile_preview: lang === "en" ? "# About me (User)\n" : "# Beni tanı (Kullanıcı)\n",
  };
}

describe("tanismaLogic saf mantık", () => {
  it("TR ve EN soru seti 50 soru, 8 kategori, 6 hızlı başlangıç ve 6 E4 sorusu taşır", () => {
    expect(TR_JSON.sorular).toHaveLength(50);
    expect(EN_JSON.sorular).toHaveLength(50);
    expect(TR_JSON.kategoriler).toHaveLength(8);
    expect(EN_JSON.kategoriler).toHaveLength(8);
    expect(visibleQuestions(TR_JSON.sorular, "hizli")).toHaveLength(6);
    expect(visibleQuestions(EN_JSON.sorular, "hizli")).toHaveLength(6);
    expect(visibleQuestions(TR_JSON.sorular, "tam")).toHaveLength(50);
    expect(TR_JSON.sorular.filter((q) => q.hassas_e4)).toHaveLength(6);
  });

  it("ilerleme, kategori dağılımı ve E3/E4 ayrımı doğru hesaplanır", () => {
    const answers = {
      q01_hitap: "Deniz",
      q13_ana_ugras: "Öğrenci",
      q45_temel_degerler: "Dürüstlük",
    };
    const pQuick = computeProgress(TR_JSON.sorular, "hizli", 2, answers, ["q02_dil_ton"]);
    expect(pQuick.current).toBe(3);
    expect(pQuick.total).toBe(6);
    expect(pQuick.answeredInView).toBe(2);
    expect(pQuick.skippedInView).toBe(1);
    expect(pQuick.e3Answered).toBe(2);
    expect(pQuick.e4Answered).toBe(1);
    expect(pQuick.answeredTotal).toBe(3);
    expect(pQuick.pct).toBe(50);

    const cats = categoryProgressList(TR_JSON.kategoriler, TR_JSON.sorular, answers);
    expect(cats[0]?.answered).toBe(1);
    expect(cats[7]?.category.hassas_e4).toBe(true);
    expect(cats[7]?.answered).toBe(1);
    expect(cats[7]?.firstIndex).toBe(44);
  });

  it("çoklu seçim açma/kapama ve özel notu deterministik korur", () => {
    const opts = ["Erken sabah", "Öğleden sonra", "Gece geç saatler"];
    let v = toggleMultiOption("", "Gece geç saatler", opts);
    expect(v).toBe("Gece geç saatler");
    v = toggleMultiOption(v, "Erken sabah", opts);
    expect(v).toBe("Erken sabah · Gece geç saatler");
    v = formatMultiAnswer(parseMultiAnswer(v, opts).selected, "kahve sonrası");
    expect(v).toBe("Erken sabah · Gece geç saatler · kahve sonrası");
    const parsed = parseMultiAnswer(v, opts);
    expect(parsed.selected).toEqual(["Erken sabah", "Gece geç saatler"]);
    expect(parsed.custom).toBe("kahve sonrası");
    v = toggleMultiOption(v, "Erken sabah", opts);
    expect(v).toBe("Gece geç saatler · kahve sonrası");
  });

  it("kip geçişinde mevcut soru indeksi korunur, sınırlar güvenle sıkıştırılır", () => {
    expect(clampIndex(-5, 6)).toBe(0);
    expect(clampIndex(99, 6)).toBe(5);
    expect(clampIndex(0, 0)).toBe(0);
    // Hızlı #2 = q13_ana_ugras -> Tam listede 12. indeks (13. soru)
    expect(mapIndexOnModeSwitch(TR_JSON.sorular, "hizli", "tam", 2)).toBe(12);
    // Tam listede hızlı olmayan bir sorudan hızlıya geçiş 0'a düşer
    expect(mapIndexOnModeSwitch(TR_JSON.sorular, "tam", "hizli", 3)).toBe(0);
  });

  it("UTF-8 bayt hesabı ve P5 durum yardımcıları doğru çalışır", () => {
    expect(utf8ByteLength("ğüşıöç")).toBe(12);
    expect(MAX_ANSWER_BYTES).toBe(4096);
    expect(TANISMA_STATUS_KEY).toBe("tanisma_durum");
    expect(parseTanismaStatus("devam_ediyor")).toBe("devam_ediyor");
    expect(parseTanismaStatus("reddedildi")).toBe("reddedildi");
    expect(parseTanismaStatus("bilinmeyen")).toBe("baslamadi");
    expect(isTanismaResumable({ status: "devam_ediyor", answered_count: 0 })).toBe(true);
    expect(isTanismaResumable({ status: "tamamlandi", answered_count: 5 })).toBe(false);
  });
});

describe("TanismaWizard TR + EN render ve gizlilik göstergeleri", () => {
  const noop = async () => ({ data: null, error: null });

  it("TR Hızlı Başlangıç görünümünde gizlilik notu, ilerleme çubuğu ve atla/ara ver düğmeleri görünür", () => {
    const html = renderToStaticMarkup(
      createElement(TanismaWizard, {
        data: makeData("tr"),
        onChangeLang: async () => {},
        onSaveDraft: noop,
        onFinish: noop,
        onClose: () => {},
      }),
    );
    expect(html).toContain('data-testid="tanisma-sihirbazi"');
    expect(html).toContain('data-testid="tanisma-gizlilik"');
    expect(html).toContain('role="progressbar"');
    expect(html).toContain(TR.tanisma.atla);
    expect(html).toContain(TR.tanisma.araVer);
    expect(html).toContain("Sana nasıl hitap edilmesini istersin?");
  });

  it("EN modunda İngilizce metinler ve Kategori 8 E4 sorusunda özel koruma rozeti görünür", () => {
    const html = renderToStaticMarkup(
      createElement(TanismaWizard, {
        data: makeData("en", { mode: "tam", current_index: 44 }),
        onChangeLang: async () => {},
        onSaveDraft: noop,
        onFinish: noop,
        onClose: () => {},
      }),
    );
    expect(html).toContain(EN.tanisma.gizlilikBaslik);
    expect(html).toContain('data-testid="tanisma-e4-rozet"');
    expect(html).toContain('data-testid="tanisma-e4-uyari"');
    expect(html).toContain(EN.tanisma.e4Rozet);
    expect(html).toContain("core values or principles");
    expect(tanismaCopy("en").baslik).toBe("Onboarding Wizard");
    expect(tanismaCopy("tr").baslik).toBe("Tanışma Sihirbazı");
  });

  it("E3 profile giden sorularda (q40, q44) kısa E3 uyarısı görünür; E4 sorusunda görünmez (TR+EN)", () => {
    for (const [lang, copy] of [["tr", TR.tanisma], ["en", EN.tanisma]] as const) {
      for (const idx of [39, 43]) {
        const html = renderToStaticMarkup(
          createElement(TanismaWizard, {
            data: makeData(lang, { mode: "tam", current_index: idx }),
            onChangeLang: async () => {},
            onSaveDraft: noop,
            onFinish: noop,
            onClose: () => {},
          }),
        );
        expect(html).toContain('data-testid="tanisma-e3-uyari"');
        expect(html).toContain(copy.e3Aciklama);
        expect(html).not.toContain('data-testid="tanisma-e4-uyari"');
      }
    }
    expect(TR.tanisma.e3Aciklama).toBe("Bu cevap profil notuna (E3) yazılır; dış yapay zekâya gönderilmez.");
    const e4Html = renderToStaticMarkup(
      createElement(TanismaWizard, {
        data: makeData("en", { mode: "tam", current_index: 44 }),
        onChangeLang: async () => {},
        onSaveDraft: noop,
        onFinish: noop,
        onClose: () => {},
      }),
    );
    expect(e4Html).not.toContain('data-testid="tanisma-e3-uyari"');
  });

  it("P5 giriş noktaları: store.tanismaOpen isAnyOverlayOpen'ı tetikler ve Ayarlar Genel sekmesinde düğme vardır", () => {
    useStore.setState({ tanismaOpen: false, setupOpen: false, paletteOpen: false, launchOpen: false, noteOpen: false, historySession: null, termlogViewer: null, browserHistoryOpen: false, browserDomOverlay: false });
    expect(isAnyOverlayOpen(useStore.getState())).toBe(false);
    useStore.setState({ tanismaOpen: true });
    expect(isAnyOverlayOpen(useStore.getState())).toBe(true);
    useStore.setState({ tanismaOpen: false });

    const prefsHtml = renderToStaticMarkup(createElement(PreferencesSection, { part: "genel" }));
    expect(prefsHtml).toContain('data-testid="ayarlar-tanisma"');
    expect(prefsHtml).toContain(TR.tanisma.ayarlarSurdur);
    expect(prefsHtml).toContain(TR.tanisma.ayarlarBastan);
    expect(prefsHtml).toContain(TR.tanisma.ayarlarBolumBaslik);
    expect(prefsHtml).toContain(TR.icerial.ayarlarDugme);
  });

  it("P5 reddetme uyarısı: TR+EN nötr metin, 'Sihirbaza Dön' ilk düğme (güvenli varsayılan), kapalıyken görünmez; Ayarlar durum rozeti var", () => {
    useStore.setState({ tanismaDismissWarningOpen: false });
    expect(renderToStaticMarkup(createElement(DismissWarningDialog, { lang: "tr" }))).toBe("");
    for (const lang of ["tr", "en"] as const) {
      const c = tanismaCopy(lang);
      const html = renderToStaticMarkup(createElement(DismissWarningContent, { lang }));
      expect(html).toContain(c.uyariAciklama.replace(/'/g, "&#x27;"));
      for (const m of c.uyariMaddeler) expect(html).toContain(m.replace(/'/g, "&#x27;"));
      expect(html.indexOf(c.uyariDon)).toBeGreaterThan(-1);
      expect(html.indexOf(c.uyariDon)).toBeLessThan(html.indexOf(c.uyariKapat));
    }
    expect(Object.keys(TR.tanisma)).toEqual(expect.arrayContaining(Object.keys(EN.tanisma)));
    expect(Object.keys(EN.tanisma)).toEqual(expect.arrayContaining(Object.keys(TR.tanisma)));
  });

  it("P5 nazik davet ve devam kartı: modal değil, bölge etiketli, kapatılabilir", () => {
    const invite = renderToStaticMarkup(createElement(TanismaNudge, { kind: "gentle_invite", onHide: () => {} }));
    expect(invite).toContain('data-testid="tanisma-davet"');
    expect(invite).toContain(TR.tanisma.davetKartBaslat);
    expect(invite).toContain(TR.tanisma.simdiDegil);
    expect(invite).not.toContain("aria-modal");
    const resume = renderToStaticMarkup(createElement(TanismaNudge, { kind: "resume_banner", onHide: () => {} }));
    expect(resume).toContain('data-testid="tanisma-devam"');
    expect(resume).toContain(TR.tanisma.devamKartDugme);
  });

  it("SetupWizard eski 00-ozet/Ben.md yerine 00-ozet/Beni tanı.md ve 00-ozet/About me.md gösterir", () => {
    const html = renderToStaticMarkup(
      createElement(SetupWizard, {
        status: null,
        onDismiss: () => {},
        onCompleted: () => {},
      }),
    );
    expect(html).not.toContain("00-ozet/Ben.md");
    expect(html).toContain("00-ozet/Beni tanı.md");
    expect(html).toContain("00-ozet/About me.md");
  });

  it("tanisma bileşenlerinde sabit hex renk, infinite animasyon veya dangerouslySetInnerHTML yoktur; max-height güvenlik payını korur", () => {
    const css = readFileSync(new URL("./tanisma.css", import.meta.url), "utf8").replace(/\/\*[\s\S]*?\*\//g, "");
    const tsx = readFileSync(new URL("./TanismaWizard.tsx", import.meta.url), "utf8");
    expect(css).not.toMatch(/#[0-9a-fA-F]{3,8}\b/);
    expect(css).not.toMatch(/\binfinite\b/);
    expect(css).toContain("calc(100dvh - 8vh - var(--sp-4))");
    expect(css).not.toContain("88vh");
    expect(tsx).not.toContain("dangerouslySetInnerHTML");
    expect(tsx).not.toContain("innerHTML");
  });
});

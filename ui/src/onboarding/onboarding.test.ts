// Madde 12 + 10: bayrak mantığı, adım atlama, konumlama, azaltılmış hareket zamanlaması, CSS/ARIA sözleşmesi.
import { readFileSync } from "node:fs";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import { TanismaNudge } from "./TanismaNudge";
import { transition } from "../lib/store";
import {
  INTRO_KEY, TOUR_KEY, TOUR_STEPS, decideFirstRun, dropStep, initialStepIds, introCanRelease, introTiming, needsScroll,
  padRect, placeCard, readFlag, rectVisible, tourDue, writeFlag, introPlan, isSkipKey,
  TANISMA_INVITE_SEEN_KEY, TANISMA_LOCK_TTL_MS, asTanismaStatus, decideTanismaFlow, readLocalTanismaStatus,
  releaseTanismaLock, resolveTanismaStatus, shouldWarnOnTanismaClose, tryAcquireTanismaLock, writeLocalTanismaStatus,
} from "./logic";

const mem = () => {
  const m = new Map<string, string>();
  return { getItem: (k: string) => m.get(k) ?? null, setItem: (k: string, v: string) => void m.set(k, v), removeItem: (k: string) => void m.delete(k) };
};

describe("ilk açılış kararı", () => {
  it("boş ayar + bayrak yok: tanıtım oynar", () => {
    expect(decideFirstRun({}, { intro: false })).toBe("intro");
  });
  it("daemon bayrağı ya da localStorage yedeği varsa tekrar oynamaz", () => {
    expect(decideFirstRun({ [INTRO_KEY]: true }, { intro: false })).toBe("seen");
    expect(decideFirstRun({}, { intro: true })).toBe("seen");
  });
  it("sürüm yükseltmesi: eski kullanıcı (ui_state/pin/kurulum kapatma) tanıtım görmez", () => {
    expect(decideFirstRun({ ui_state: {} }, { intro: false })).toBe("existing");
    expect(decideFirstRun({ project_pins: {} }, { intro: false })).toBe("existing");
    expect(decideFirstRun({ setup_dismissed: true }, { intro: false })).toBe("existing");
    expect(decideFirstRun({ terminal_layout: {} }, { intro: false })).toBe("existing");
  });
  it("tur: aday + görülmedi ise çıkar; görüldü ya da aday değilse çıkmaz", () => {
    expect(tourDue({}, { tour: false, candidate: true })).toBe(true);
    expect(tourDue({}, { tour: false, candidate: false })).toBe(false);
    expect(tourDue({ [TOUR_KEY]: true }, { tour: false, candidate: true })).toBe(false);
    expect(tourDue({}, { tour: true, candidate: true })).toBe(false);
  });
  it("localStorage okuma/yazma kapalı ya da hatalıysa çökmez", () => {
    const bad = { getItem: () => { throw new Error("x"); }, setItem: () => { throw new Error("x"); }, removeItem: () => { throw new Error("x"); } };
    expect(readFlag(bad, "a")).toBe(false);
    expect(() => writeFlag(bad, "a", true)).not.toThrow();
    expect(readFlag(undefined, "a")).toBe(false);
    const m = mem();
    writeFlag(m, "a", true);
    expect(readFlag(m, "a")).toBe(true);
    writeFlag(m, "a", false);
    expect(readFlag(m, "a")).toBe(false);
  });
});

describe("açılış zamanlaması ve bırakma", () => {
  it("normal 2-3 sn, azaltılmış harekette tek kare ve kısa solma", () => {
    const n = introTiming(false);
    expect(n.holdAt + n.fadeMs).toBeGreaterThanOrEqual(2000);
    expect(n.holdAt + n.fadeMs).toBeLessThanOrEqual(3000);
    const r = introTiming(true);
    expect(r.holdAt + r.fadeMs).toBeLessThan(1500);
    expect(r.fadeMs).toBeLessThanOrEqual(300);
  });
  it("daemon hazır olmadan arayüz açılmaz; başlatılıyor beklemesinde tutar, hata durumunda bırakır", () => {
    expect(introCanRelease({ loaded: false, conn: "connecting", starting: true })).toBe(false);
    expect(introCanRelease({ loaded: false, conn: "online", starting: false })).toBe(false); // snapshot bekleniyor
    expect(introCanRelease({ loaded: false, conn: "offline", starting: true })).toBe(false);
    expect(introCanRelease({ loaded: true, conn: "online", starting: false })).toBe(true);
    expect(introCanRelease({ loaded: false, conn: "mismatch", starting: false })).toBe(true);
    expect(introCanRelease({ loaded: false, conn: "offline", starting: false })).toBe(true);
    expect(introCanRelease({ loaded: false, conn: "unauthorized", starting: false })).toBe(true);
  });
});

describe("tur adımları", () => {
  it("6-9 adım, benzersiz kimlik, kararlı data-tour seçicileri", () => {
    expect(TOUR_STEPS.length).toBeGreaterThanOrEqual(6);
    expect(TOUR_STEPS.length).toBeLessThanOrEqual(9);
    expect(new Set(TOUR_STEPS.map((s) => s.id)).size).toBe(TOUR_STEPS.length);
    for (const s of TOUR_STEPS) expect(s.selector).toMatch(/^\[data-tour="[a-z-]+"\](, \[data-tour="[a-z-]+"\])*$/);
  });
  it("hedefi olmayan isteğe bağlı adım baştan elenir; zorunlu adımlar kalır (v0.3: Worktree sekmesi kalktı)", () => {
    expect(TOUR_STEPS.map((s) => s.id)).not.toContain("worktree");
    const steps = [...TOUR_STEPS, { id: "secmeli", selector: '[data-tour="secmeli"]', optional: true, title: "Seçmeli", body: "deneme" }];
    const withOpt = initialStepIds(steps, () => true);
    const noOpt = initialStepIds(steps, (sel) => !sel.includes("secmeli"));
    expect(withOpt).toContain("secmeli");
    expect(noOpt).not.toContain("secmeli");
    expect(noOpt.length).toBe(withOpt.length - 1);
  });
  it("hedefi bulunamayan adım ileri yönde sonrakine, geri yönde öncekine düşer; kalmazsa bitirir", () => {
    expect(dropStep(["a", "b", "c"], 1, 1)).toEqual({ ids: ["a", "c"], pos: 1 });
    expect(dropStep(["a", "b", "c"], 1, -1)).toEqual({ ids: ["a", "c"], pos: 0 });
    expect(dropStep(["a", "b", "c"], 2, 1)).toEqual({ ids: ["a", "b"], pos: null });
    expect(dropStep(["a", "b", "c"], 0, -1)).toEqual({ ids: ["b", "c"], pos: 0 });
    expect(dropStep(["a"], 0, 1)).toEqual({ ids: [], pos: null });
  });
});

describe("kart konumu", () => {
  const vp = { w: 1280, h: 800 };
  const card = { w: 340, h: 180 };
  it("hedefin altına sığarsa alta koyar", () => {
    const p = placeCard({ left: 100, top: 100, width: 200, height: 40 }, card, vp);
    expect(p.side).toBe("bottom");
    expect(p.top).toBe(154);
  });
  it("altta yer yoksa üste, o da yoksa yana", () => {
    expect(placeCard({ left: 400, top: 700, width: 200, height: 60 }, card, vp).side).toBe("top");
    expect(placeCard({ left: 8, top: 0, width: 220, height: 800 }, card, vp).side).toBe("right");
    expect(placeCard({ left: 1000, top: 0, width: 280, height: 800 }, card, vp).side).toBe("left");
  });
  it("her zaman görünür alanda kalır (1280 dar pencere, kenara yakın hedef)", () => {
    for (const t of [
      { left: 0, top: 0, width: 50, height: 30 }, { left: 1250, top: 770, width: 30, height: 30 },
      { left: 0, top: 0, width: 1280, height: 800 }, { left: 640, top: 400, width: 1, height: 1 },
    ]) {
      const p = placeCard(t, card, vp);
      expect(p.left).toBeGreaterThanOrEqual(8);
      expect(p.left + card.w).toBeLessThanOrEqual(vp.w - 8 + 0.001);
      expect(p.top).toBeGreaterThanOrEqual(8);
      expect(p.top + card.h).toBeLessThanOrEqual(vp.h);
    }
  });
  it("hedef yoksa ortalar; boyutsuz hedef görünmez sayılır; dışarıdaki hedef kaydırılır", () => {
    expect(placeCard(null, card, vp).side).toBe("center");
    expect(rectVisible({ left: 0, top: 0, width: 0, height: 10 })).toBe(false);
    expect(rectVisible(null)).toBe(false);
    expect(needsScroll({ left: 0, top: 790, width: 10, height: 30 }, vp)).toBe(true);
    expect(needsScroll({ left: 10, top: 10, width: 10, height: 30 }, vp)).toBe(false);
    expect(padRect({ left: 10, top: 10, width: 20, height: 20 }, 4)).toEqual({ left: 6, top: 6, width: 28, height: 28 });
  });
});

describe("kaynak sözleşmesi (ARIA, klavye, azaltılmış hareket, token)", () => {
  const read = (f: string) => readFileSync(new URL(f, import.meta.url), "utf8");
  const tour = read("./Tour.tsx");
  const intro = read("./Intro.tsx");
  const css = read("./onboarding.css");
  it("tur kartı modal diyalog: aria-modal, başlık/açıklama bağı, Esc = atla, ok tuşları", () => {
    expect(tour).toContain('role="dialog"');
    expect(tour).toContain('aria-modal="true"');
    expect(tour).toContain("aria-labelledby");
    expect(tour).toContain("aria-describedby");
    expect(tour).toContain("handleDialogKeyDown"); // odak tuzağı
    expect(tour).toContain('e.key !== "Escape"'); // Esc = atla (pencere düzeyinde)
    expect(tour).toContain('"ArrowRight"');
    expect(tour).toContain('"ArrowLeft"');
    expect(tour).toContain("Adım {pos + 1}/{ids.length}");
  });
  it("tur yeniden boyutlanma, kaydırma ve rota değişimine tepki verir", () => {
    expect(tour).toContain('addEventListener("resize"');
    expect(tour).toContain('addEventListener("scroll"');
    expect(tour).toContain("scrollIntoView");
    expect(tour).toContain("isConnected");
  });
  it("açılış Esc/boşluk/tıkla atlanır", () => {
    expect(isSkipKey("Escape") && isSkipKey(" ")).toBe(true);
    expect(intro).toContain("isSkipKey");
    expect(intro).toContain("onClick");
  });
  it("CSS: azaltılmış hareket kolları var, sabit renk yok", () => {
    expect(css).toContain("prefers-reduced-motion");
    expect(css).toContain('data-reduced="true"');
    expect(css).not.toMatch(/#[0-9a-fA-F]{3,8}\b/);
    expect(css).not.toMatch(/\brgba?\(/);
  });
  it("logo yer tutucusu tek dosyada", () => {
    expect(intro).toContain("BrandMark");
    expect(read("./BrandMark.tsx")).toContain("Masa");
  });
});

describe("düzeltme turu 1 (denetim: Y1, O1-O3, D1-D5)", () => {
  const read = (f: string) => readFileSync(new URL(f, import.meta.url), "utf8");
  const tour = read("./Tour.tsx");
  const intro = read("./Intro.tsx");
  const host = read("./Onboarding.tsx");

  it("Y1: daemon ayarları gelene dek karar 'wait' (tanıtım başlamaz); geciken snapshot'ta mevcut kullanıcı tanıtım görmez", () => {
    // Zaman çizelgesi: t=0..1200 ms snapshot yok -> her anda wait; sonra setup_dismissed ile gelir -> existing.
    for (let step = 0; step < 4; step++) {
      expect(introPlan({ loaded: false, settings: {}, localIntro: false })).toBe("wait");
    }
    expect(introPlan({ loaded: true, settings: { setup_dismissed: true }, localIntro: false })).toBe("existing");
    expect(introPlan({ loaded: true, settings: {}, localIntro: false })).toBe("intro");
    expect(introPlan({ loaded: true, settings: {}, localIntro: true })).toBe("seen");
  });
  it("Y1: Onboarding zamanlayıcıyla geçici oynatma yapmaz; karar yalnız introPlan'a bağlı", () => {
    expect(host).not.toContain("PROVISIONAL_MS");
    expect(host).toContain("introPlan(");
    expect(host).toContain('plan === "wait"');
  });
  it("Y1 alt bulgu: daemon gelmezse işaret yazılmaz, yeni kullanıcı adaylığı bağlanınca değerlendirilir", () => {
    const m = mem();
    // wait durumunda hiçbir bayrak yazılmaz (karar verilmedi)
    expect(introPlan({ loaded: false, settings: {}, localIntro: readFlag(m, "masa.ilk_acilis_goruldu") })).toBe("wait");
    expect(readFlag(m, "masa.ilk_acilis_goruldu")).toBe(false);
    expect(readFlag(m, "masa.tur_aday")).toBe(false);
    // sonraki bağlantı: temiz ayarlar -> intro
    expect(introPlan({ loaded: true, settings: {}, localIntro: false })).toBe("intro");
  });
  it("O1: boyutsuzlaşan hedef yeniden aranır; kart hedef yokken ortada kalır, görünmez kalmaz", () => {
    expect(tour).toContain("!rectVisible(next)");
    expect(tour).toContain("setSeek");
    expect(tour).toContain("rect && cardSize ? placeCard(spot, cardSize, vp)");
    expect(placeCard(null, { w: 300, h: 150 }, { w: 800, h: 600 }).side).toBe("center");
  });
  it("O2: başlık/gövde aria ile bağlı, odak her adımda başlığa", () => {
    expect(tour).toContain("aria-labelledby={titleId}");
    expect(tour).toContain("aria-describedby={`${progressId} ${bodyId}`}");
    expect(tour).toContain("ref={titleRef} tabIndex={-1}");
    expect(tour).toContain("titleRef.current");
    expect(tour).not.toContain('aria-live="polite"');
  });
  it("O3: tanıtım odağı alır, arka plan inert, role=status okunur, tuşlar yalnız odak intro'dayken yakalanır", () => {
    expect(intro).toContain("inert = true");
    expect(intro).toContain("inert = false");
    expect(intro).toContain('role="status"');
    expect(intro).toContain("rootRef.current?.focus");
    expect(intro).toContain("rootRef.current?.contains(at)");
    expect(intro).toContain("createPortal");
    expect(["Escape", " ", "Enter"].every(isSkipKey)).toBe(true);
    expect(isSkipKey("a")).toBe(false);
    expect(isSkipKey("Tab")).toBe(false);
  });
  it("D1: Esc yalnız tur en üstteyken turu kapatır", () => {
    expect(tour).toContain("otherModalOpen(rootRef.current)");
    expect(tour.indexOf("otherModalOpen(rootRef.current)")).toBeLessThan(tour.indexOf("stopImmediatePropagation"));
  });
  it("D2: hedef beklemesi toleranslı ve atlanan adım kullanıcıya bildirilir; hepsi elenirse görüldü sayılmaz", () => {
    expect(Number(/FIND_TIMEOUT_MS = (\d+)/.exec(tour)?.[1])).toBeGreaterThanOrEqual(5000);
    expect(tour).toContain("bulunamadığı için atlandı");
    expect(tour).toContain('"unavailable"');
    expect(host).toContain('why === "unavailable"');
  });
  it("D3: bu oturumda biten tur, bayrak yazılamasa da yeniden başlamaz", () => {
    expect(tourDue({}, { tour: false, candidate: true, endedThisSession: true })).toBe(false);
    expect(tourDue({}, { tour: false, candidate: true, endedThisSession: false })).toBe(true);
    expect(host).toContain("setTourEnded(true)");
  });
  it("D4: ViewTransition 'skipped' reddi yakalanır, başka hata yutulmaz", async () => {
    const abort = Object.assign(new Error("skipped"), { name: "AbortError" });
    const unhandled = vi.fn();
    process.on("unhandledRejection", unhandled);
    const mk = (err: unknown) => ({ ready: Promise.reject(err), finished: Promise.reject(err), updateCallbackDone: Promise.reject(err) });
    const g = globalThis as unknown as { document?: unknown };
    const old = g.document;
    g.document = { documentElement: { dataset: {} }, startViewTransition: () => mk(abort) };
    try {
      transition(() => undefined);
      await new Promise((r) => setTimeout(r, 20));
      expect(unhandled).not.toHaveBeenCalled();
    } finally {
      process.off("unhandledRejection", unhandled);
      g.document = old;
    }
  });
  it("D5: arka plan tıklaması odağı düşürmez; kart dışına çıkan odak geri alınır", () => {
    expect(tour).toContain("onMouseDown={(e) => e.preventDefault()");
    expect(tour).toContain('addEventListener("focusin"');
  });
});

describe("v0.4 P5: Tanışma akış kararı", () => {
  const base = { loaded: true, settings: {} as Record<string, unknown>, localCandidate: false, localInviteSeen: false, localIntro: false };
  it("daemon ayarları gelmeden karar verilmez (geç yüklenen daemon)", () => {
    expect(decideTanismaFlow({ ...base, loaded: false, localCandidate: true })).toBe("wait");
  });
  it("sıfır kurulum: otomatik açılır; aynı oturumda bir kez, sonra tekrar zorlanmaz", () => {
    expect(decideTanismaFlow({ ...base, localCandidate: true })).toBe("auto_open");
    expect(decideTanismaFlow({ ...base, localCandidate: true, endedThisSession: true })).toBe("none");
  });
  it("tamamlandı/reddedildi: tekrar zorla açılmaz, localStorage temizlense bile (daemon ayarı öncelikli)", () => {
    for (const st of ["tamamlandi", "reddedildi"]) {
      expect(decideTanismaFlow({ ...base, localCandidate: true, settings: { tanisma_durum: st } })).toBe("none");
    }
    expect(decideTanismaFlow({ ...base, localCandidate: true, localStatus: "reddedildi" })).toBe("none");
  });
  it("yarım kaldı: modal zorlamaz, göze batmayan devam kartı", () => {
    expect(decideTanismaFlow({ ...base, localCandidate: true, settings: { tanisma_durum: "devam_ediyor" } })).toBe("resume_banner");
  });
  it("v0.3'ten yükseltme: bir kez nazik davet, sonra susar; zorlama yok", () => {
    const up = { ...base, settings: { ilk_acilis_goruldu: true } };
    expect(decideTanismaFlow(up)).toBe("gentle_invite");
    expect(decideTanismaFlow({ ...up, localInviteSeen: true })).toBe("none");
    expect(decideTanismaFlow({ ...up, settings: { ...up.settings, [TANISMA_INVITE_SEEN_KEY]: true } })).toBe("none");
  });
  it("durum çözümü: canlı daemon > daemon ayarı > yerel yedek > baslamadi; geçersiz değer yok sayılır", () => {
    expect(resolveTanismaStatus({ tanisma_durum: "reddedildi" }, "tamamlandi", "baslamadi")).toBe("tamamlandi");
    expect(resolveTanismaStatus({ tanisma_durum: "reddedildi" }, null, "tamamlandi")).toBe("reddedildi");
    expect(resolveTanismaStatus({}, null, "devam_ediyor")).toBe("devam_ediyor");
    expect(resolveTanismaStatus({ tanisma_durum: "bozuk" }, undefined, undefined)).toBe("baslamadi");
    expect(asTanismaStatus(42)).toBeNull();
  });
  it("kapatma uyarısı: yeni/yarım otomatik açılışta var; tamamlanmış, reddedilmiş ve elle açılıp ara verilmişte yok", () => {
    expect(shouldWarnOnTanismaClose("baslamadi", false)).toBe(true);
    expect(shouldWarnOnTanismaClose(null, true)).toBe(true);
    expect(shouldWarnOnTanismaClose("devam_ediyor", true)).toBe(true);
    expect(shouldWarnOnTanismaClose("devam_ediyor", false)).toBe(false);
    expect(shouldWarnOnTanismaClose("tamamlandi", true)).toBe(false);
    expect(shouldWarnOnTanismaClose("reddedildi", true)).toBe(false);
  });
});

describe("v0.4 P5: yerel durum, çoklu pencere kilidi, depolama kapalı", () => {
  it("yerel durum yazılır/okunur; bozuk değer ve kapalı depolama sessizce yok sayılır", () => {
    const m = mem();
    writeLocalTanismaStatus(m, "reddedildi");
    expect(readLocalTanismaStatus(m)).toBe("reddedildi");
    m.setItem("masa.tanisma_durum", "???");
    expect(readLocalTanismaStatus(m)).toBeNull();
    const broken = { getItem: () => { throw new Error("kapalı"); }, setItem: () => { throw new Error("kapalı"); }, removeItem: () => { throw new Error("kapalı"); } };
    expect(() => writeLocalTanismaStatus(broken, "tamamlandi")).not.toThrow();
    expect(readLocalTanismaStatus(broken)).toBeNull();
    expect(readLocalTanismaStatus(undefined)).toBeNull();
    expect(tryAcquireTanismaLock(broken, "a")).toBe(true);
    expect(tryAcquireTanismaLock(undefined, "a")).toBe(true);
  });
  it("çift açılış: ikinci pencere kilit sürerken açamaz; süre dolunca ya da bırakılınca açar", () => {
    const m = mem();
    expect(tryAcquireTanismaLock(m, "a", 1000)).toBe(true);
    expect(tryAcquireTanismaLock(m, "a", 1500)).toBe(true);
    expect(tryAcquireTanismaLock(m, "b", 2000)).toBe(false);
    expect(tryAcquireTanismaLock(m, "b", 1500 + TANISMA_LOCK_TTL_MS + 1)).toBe(true);
    releaseTanismaLock(m, "a"); // sahibi değil: kilit kalır
    expect(tryAcquireTanismaLock(m, "a", 1500 + TANISMA_LOCK_TTL_MS + 2)).toBe(false);
    releaseTanismaLock(m, "b");
    expect(tryAcquireTanismaLock(m, "a", 1500 + TANISMA_LOCK_TTL_MS + 3)).toBe(true);
  });
});

describe("TanismaNudge yerleşim ve çoklu dil sözleşmesi", () => {
  it("TR ve EN davet/devam kartları sarmalı düğme kabında tek satır taşmasız biçimlenir", () => {
    const trHtml = renderToStaticMarkup(createElement(TanismaNudge, { kind: "gentle_invite", onHide: () => {} }));
    expect(trHtml).toContain('class="tanisma-nudge-actions"');
    expect(trHtml).toContain("Tanışmayı başlat");
    expect(trHtml).toContain("Veri rehberini aç");
    expect(trHtml).toContain("Şimdi değil");

    const enHtml = renderToStaticMarkup(createElement(TanismaNudge, { kind: "gentle_invite", lang: "en", onHide: () => {} }));
    expect(enHtml).toContain('class="tanisma-nudge-actions"');
    expect(enHtml).toContain("Start onboarding");
    expect(enHtml).toContain("Open Data Guide");
    expect(enHtml).toContain("Not now");

    const resumeHtml = renderToStaticMarkup(createElement(TanismaNudge, { kind: "resume_banner", onHide: () => {} }));
    expect(resumeHtml).toContain('data-testid="tanisma-devam"');
    expect(resumeHtml).not.toContain("Veri rehberini aç");
  });

  it("CSS sarmalama, tek satır, esnek yükseklik ve reduced-motion kurallarını taşır", () => {
    const css = readFileSync(new URL("./onboarding.css", import.meta.url), "utf8");
    expect(css).toMatch(/\.tanisma-nudge-actions\s*\{[^}]*flex-wrap:\s*wrap/);
    expect(css).toMatch(/\.tanisma-nudge-actions\s+\.btn\s*\{[^}]*height:\s*auto/);
    expect(css).toMatch(/\.tanisma-nudge-actions\s+\.btn\s*\{[^}]*min-height:\s*var\(--control-h\)/);
    expect(css).toMatch(/\.tanisma-nudge-actions\s+\.btn\s*\{[^}]*white-space:\s*nowrap/);
    expect(css).toMatch(/@media\s*\(prefers-reduced-motion:\s*reduce\)\s*\{\s*\.tanisma-nudge\s*\{\s*animation:\s*none;/);
  });
});

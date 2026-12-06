// F3-6: grafik galerisi (charts-galeri.html): görsel regresyon, klavye, hareket ayarı, dar ekran, konsol temizliği.
import { expect, test } from "@playwright/test";
import type { Page } from "@playwright/test";

const SHOTS = process.env.MASA_SHOTS ?? "e2e/__screenshots__";

async function open(page: Page, query = "") {
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(`pageerror: ${e.message}`));
  page.on("console", (m) => { if (m.type() === "error" || m.type() === "warning") errors.push(`${m.type()}: ${m.text()}`); });
  await page.goto(`/charts-galeri.html${query}`);
  await page.waitForSelector("#galeri .chart");
  await page.evaluate(() => document.fonts.ready.then(() => undefined));
  await page.waitForTimeout(900); // giriş animasyonları (320 ms + kademe) bitsin
  return errors;
}

const section = (page: Page, name: string) => page.locator(`section[aria-label="${name}"]`);

test("koyu tema: dört biçim ekran görüntüleri ve konsol temiz", async ({ page }) => {
  const errors = await open(page);
  await section(page, "Çizgi grafik").screenshot({ path: `${SHOTS}/f3-6-1-cizgi.png` });
  await section(page, "Çubuk grafik").screenshot({ path: `${SHOTS}/f3-6-2-cubuk.png` });
  await section(page, "Isı ızgarası").screenshot({ path: `${SHOTS}/f3-6-3-isi.png` });
  await section(page, "Zaman şeridi").screenshot({ path: `${SHOTS}/f3-6-4-serit.png` });
  expect(errors).toEqual([]);
});

test("açık tema önizlemesi: aynı token adlarıyla ikinci değer kümesi", async ({ page }) => {
  const errors = await open(page, "?tema=acik");
  await page.screenshot({ path: `${SHOTS}/f3-6-5-acik.png`, fullPage: true });
  // Renk token'dan gelir: çizgi rengi açık temada koyu temadakinden farklı olmalı.
  const ink = await page.locator(".chart-line").first().evaluate((el) => getComputedStyle(el).stroke);
  expect(ink).not.toBe("rgb(182, 162, 247)");
  expect(errors).toEqual([]);
});

test("erişilebilirlik: adlı grup, gizli tablo, tek durak noktası, ok tuşlarıyla gezinti", async ({ page }) => {
  await open(page);
  // Her tam grafik adlandırılmış ve gizli veri tablosu var.
  const groups = page.locator("svg[role='group']");
  const n = await groups.count();
  expect(n).toBeGreaterThanOrEqual(12);
  for (let i = 0; i < n; i++) {
    const name = await groups.nth(i).evaluate((svg) => {
      const id = svg.getAttribute("aria-labelledby");
      return id ? document.getElementById(id)?.textContent ?? "" : "";
    });
    expect(name.length, `grup ${i}`).toBeGreaterThan(3);
  }
  expect(await page.locator(".chart-sr table").count()).toBeGreaterThanOrEqual(12);

  // Roving tabindex: grafik başına tek tabIndex=0.
  const first = page.locator("section[aria-label='Çizgi grafik'] svg[role='group']").first();
  expect(await first.locator("[tabindex='0']").count()).toBe(1);

  // Klavye: Sekme ile ilk noktaya, ok tuşuyla ilerle; okuma satırı değişir.
  const p0 = first.locator("circle.chart-point").first();
  await p0.focus();
  const readout = first.locator(".chart-readout");
  const a = await readout.textContent();
  expect(a).toMatch(/\d/);
  await page.keyboard.press("ArrowRight");
  const b = await readout.textContent();
  expect(b).not.toBe(a);
  await page.keyboard.press("End");
  const c = await readout.textContent();
  expect(c).toMatch(/\d/);
  await page.keyboard.press("Home");
  expect(await readout.textContent()).toBe(a);
  // Çubuk grafiği
  const bar = page.locator("section[aria-label='Çubuk grafik'] svg[role='group']").first();
  await bar.locator("rect.chart-hit").first().focus();
  await page.keyboard.press("ArrowRight");
  expect(await bar.locator(".chart-readout").textContent()).toContain("Sal");
  // Isı ızgarası: yukarı/aşağı gün, sol/sağ hafta
  const heat = page.locator("section[aria-label='Isı ızgarası'] svg[role='group']").first();
  await heat.locator("rect.chart-heat-cell:not(.chart-heat-key)").first().focus();
  const h0 = await heat.locator(".chart-readout").textContent();
  await page.keyboard.press("ArrowRight");
  expect(await heat.locator(".chart-readout").textContent()).not.toBe(h0);
  await page.screenshot({ path: `${SHOTS}/f3-6-6-odak.png`, clip: await heat.evaluate((el) => {
    const r = el.getBoundingClientRect();
    return { x: Math.max(0, r.x - 8), y: Math.max(0, r.y - 8), width: r.width + 16, height: r.height + 16 };
  }) });
});

test("büyük seri seyreltilir: 5000 nokta, DOM sınırlı", async ({ page }) => {
  await open(page);
  const big = page.locator("svg[role='group']").filter({ hasText: "Uzun seri" }).first();
  const pts = await big.locator("circle.chart-point").count();
  expect(pts).toBeGreaterThan(50);
  expect(pts).toBeLessThanOrEqual(240);
  const events = page.locator("svg[role='group']").filter({ hasText: "Çok karar" }).first();
  expect(await events.locator("circle.chart-marker").count()).toBe(200);
});

test("hareketi azalt: çubuklar ölçeklenerek değil yalnız solarak girer", async ({ page }) => {
  await open(page, "?hareket=azalt");
  const from = await page.locator(".chart").first().evaluate((el) => getComputedStyle(el).getPropertyValue("--chart-grow-from").trim());
  expect(from).toBe("1");
  const dur = await page.locator(".chart-bar").first().evaluate((el) => getComputedStyle(el).animationDuration);
  expect(dur).toBe("0.12s");
});

test("işletim sistemi hareketi azalt tercihi de uygulanır", async ({ page }) => {
  await page.emulateMedia({ reducedMotion: "reduce" });
  await open(page);
  const from = await page.locator(".chart").first().evaluate((el) => getComputedStyle(el).getPropertyValue("--chart-grow-from").trim());
  expect(from).toBe("1");
});

test("dar ekran (360 px): yatay taşma yok, grafikler kapsayıcıya sığar", async ({ page }) => {
  await page.setViewportSize({ width: 360, height: 800 });
  const errors = await open(page);
  const over = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
  expect(over).toBeLessThanOrEqual(0);
  const bad = await page.locator(".chart svg").evaluateAll((svgs) =>
    svgs.filter((s) => s.getBoundingClientRect().width > (s.parentElement?.getBoundingClientRect().width ?? 0) + 1).length);
  expect(bad).toBe(0);
  await section(page, "Çizgi grafik").screenshot({ path: `${SHOTS}/f3-6-7-dar.png` });
  expect(errors).toEqual([]);
});

test("yeniden boyutlandırma: ResizeObserver grafiği yeni genişliğe uyarlar", async ({ page }) => {
  await open(page);
  const svg = page.locator("section[aria-label='Çizgi grafik'] .chart svg").first();
  const w1 = await svg.evaluate((s) => s.getBoundingClientRect().width);
  await page.setViewportSize({ width: 480, height: 800 }); // tek sütun: kart genişler
  await page.waitForTimeout(300);
  const [w2, host] = await svg.evaluate((s) => [s.getBoundingClientRect().width, s.parentElement!.getBoundingClientRect().width]);
  expect(w2).toBeGreaterThan(w1);
  expect(Math.abs(w2 - host)).toBeLessThanOrEqual(1);
});

test("denetim: bozuk prop/veri sayfayı çökertmez, uyarı yok, gizli kapsayıcı açılınca genişliğe uyar", async ({ page }) => {
  const errors = await open(page);
  const sec = section(page, "Denetim");
  // Bozuk zaman damgası (1e15) eskiden dayIndex'te TypeError ile tüm sayfayı düşürüyordu.
  await expect(sec.locator("svg[role='group']")).toHaveCount(5); // 4 görünür + gizli kapsayıcıdaki
  // Kayan nokta gürültüsü yinelenen tik (React anahtar uyarısı) üretmez.
  const ticks = await sec.locator("svg[role='group']").first().locator(".chart-grid text").allTextContents();
  expect(new Set(ticks).size).toBe(ticks.length);
  // NaN prop: SVG ölçüleri sayı.
  const dims = await sec.locator(".chart svg").evaluateAll((svgs) => svgs.map((s) => [s.getAttribute("width"), s.getAttribute("height")]).flat());
  expect(dims.every((d) => d != null && Number.isFinite(Number(d)))).toBe(true);
  // ZWJ emoji etiketi yarım bölünmez: aile emojisi çıkarılınca geriye parçası kalmaz.
  const labels = await sec.locator(".chart-event-label").allTextContents();
  expect(labels.length).toBeGreaterThan(0);
  for (const l of labels) expect(l.replaceAll("👨‍👩‍👧‍👦", "")).not.toMatch(/[\u{1F466}-\u{1F469}‍]/u);
  // Gizli kapsayıcı: açılınca kapsayıcıya uyar.
  await page.evaluate(() => { document.getElementById("gizli")!.hidden = false; });
  await page.waitForTimeout(200);
  const [w, host] = await page.locator("#gizli svg").evaluate((s) => [s.getBoundingClientRect().width, s.parentElement!.getBoundingClientRect().width]);
  expect(Math.abs(w - host)).toBeLessThanOrEqual(1);
  expect(errors).toEqual([]);
});

test("denetim: boş grafik odak tuzağı kurmaz, Sekme grafikten çıkar", async ({ page }) => {
  await open(page);
  expect(await page.locator(".chart-empty [tabindex]").count()).toBe(0);
  const first = page.locator("section[aria-label='Çubuk grafik'] svg[role='group']").first();
  await first.locator("[tabindex='0']").focus();
  await page.keyboard.press("Tab");
  expect(await first.evaluate((svg) => svg.contains(document.activeElement))).toBe(false);
});

test("denetim: dar ısı ızgarasında okuma satırı lejantla çakışmaz", async ({ page }) => {
  await page.setViewportSize({ width: 360, height: 800 });
  await open(page);
  const heat = page.locator("section[aria-label='Isı ızgarası'] svg[role='group']").first();
  await heat.locator("rect.chart-heat-cell:not(.chart-heat-key)").first().focus();
  const overlap = await heat.evaluate((svg) => {
    const ro = svg.querySelector(".chart-readout")!.getBoundingClientRect();
    return Array.from(svg.querySelectorAll(".chart-heat-key, g[transform] text")).some((el) => {
      const r = el.getBoundingClientRect();
      return r.right > ro.left && r.left < ro.right && r.bottom > ro.top && r.top < ro.bottom;
    });
  });
  expect(overlap).toBe(false);
});

import { describe, expect, it } from "vitest";
import { accountName, historyQueryOk, sessionTitle, shortWhen } from "./history";

describe("P29 geçmiş yardımcıları", () => {
  it("palet en az 2 anlamlı karakterde arar", () => {
    expect(historyQueryOk("")).toBe(false);
    expect(historyQueryOk("a")).toBe(false);
    expect(historyQueryOk('" * "')).toBe(false);
    expect(historyQueryOk("ıs")).toBe(true);
    expect(historyQueryOk("ş ç")).toBe(true);
  });

  it("başlık etiketleri atar, boşsa adsız", () => {
    expect(sessionTitle({ title: "<command-name>/model</command-name> sonra iş" })).toBe("/model sonra iş");
    expect(sessionTitle({ title: null })).toBe("Adsız oturum");
    expect(sessionTitle({ title: "   " })).toBe("Adsız oturum");
  });

  it("kısa tarih", () => {
    const now = new Date(2026, 10, 17, 15, 0).getTime();
    expect(shortWhen(new Date(2026, 10, 17, 9, 5).getTime(), now)).toBe("09:05");
    expect(shortWhen(new Date(2026, 2, 3).getTime(), now)).toBe("3.03");
    expect(shortWhen(new Date(2025, 0, 9).getTime(), now)).toBe("9.01.2025");
    expect(shortWhen(null, now)).toBe("");
  });

  it("hesap etiketi", () => {
    const accs = [{ id: "h2", label: "Hesap 2" }];
    expect(accountName("h2", accs)).toBe("Hesap 2");
    expect(accountName("yok", accs)).toBe("yok");
    expect(accountName(null, accs)).toBe("");
  });
});

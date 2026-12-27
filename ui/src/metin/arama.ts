// 0.6.0 #14: küresel arama metinleri (TR + EN). Dil: kasaLang (Windows dili).
import { kasaLang } from "./kasa";

export type AramaDil = "tr" | "en";
export const ARAMA_KINDS = ["turn", "session", "template", "file", "project"] as const;
export type AramaKind = (typeof ARAMA_KINDS)[number];
export type AramaTab = "all" | AramaKind;
export const ARAMA_TABS: readonly AramaTab[] = ["all", ...ARAMA_KINDS];

export interface AramaCopy {
  readonly yerTutucu: string;
  readonly kategoriEtiket: string;
  readonly sekmeler: Record<AramaTab, string>;
  readonly sonucTur: Record<AramaKind, string>;
  readonly sonuclar: string;
  readonly komutlar: string;
  readonly dizinleniyor: string;
  readonly sonucYok: string;
  readonly sonucYokHenuz: string;
  readonly aramaHatasi: string;
  readonly komutYok: string;
  readonly dahaFazla: (gosterilen: number, toplam: number) => string;
  readonly sablonUygunYok: string;
}

const TR: AramaCopy = {
  yerTutucu: "Geçmişte ara, şablon ya da dosya bul…",
  kategoriEtiket: "Arama kategorileri",
  sekmeler: { all: "Tümü", turn: "Turlar", session: "Oturumlar", template: "Şablonlar", file: "Dosyalar", project: "Alanlar" },
  sonucTur: { turn: "Tur", session: "Oturum", template: "Şablon", file: "Dosya", project: "Alan" },
  sonuclar: "Sonuçlar",
  komutlar: "Komutlar",
  dizinleniyor: "dizinleniyor",
  sonucYok: "Eşleşen sonuç yok",
  sonucYokHenuz: "Henüz sonuç yok; geçmiş dizinleniyor, birazdan yeniden dene",
  aramaHatasi: "Arama yapılamadı; yeniden dene",
  komutYok: "Eşleşen komut yok",
  dahaFazla: (gosterilen, toplam) => `${gosterilen} / ${toplam} sonuç · daraltmak için yaz`,
  sablonUygunYok: "Şablon için uygun proje ya da profil yok",
};

const EN: AramaCopy = {
  yerTutucu: "Search history, find a template or file…",
  kategoriEtiket: "Search categories",
  sekmeler: { all: "All", turn: "Turns", session: "Sessions", template: "Templates", file: "Files", project: "Workspaces" },
  sonucTur: { turn: "Turn", session: "Session", template: "Template", file: "File", project: "Workspace" },
  sonuclar: "Results",
  komutlar: "Commands",
  dizinleniyor: "indexing",
  sonucYok: "No matching results",
  sonucYokHenuz: "No results yet; history is being indexed, try again in a moment",
  aramaHatasi: "The search failed; try again",
  komutYok: "No matching command",
  dahaFazla: (gosterilen, toplam) => `${gosterilen} / ${toplam} results · type to narrow`,
  sablonUygunYok: "No suitable project or profile for this template",
};

export const ARAMA_TR = TR;
export const ARAMA_EN = EN;

export function aramaCopy(lang: AramaDil = kasaLang()): AramaCopy {
  return lang === "en" ? EN : TR;
}

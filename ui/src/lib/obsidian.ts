// W2-E madde 20: Obsidian'da aç. Kabuk yalnız `obsidian://open?vault=&file=` üretir (open_obsidian); burada yalnız
// vault klasör adı ve not adı hesaplanır, hata kodu insan diline çevrilir.
export const OBSIDIAN_DOWNLOAD_URL = "https://obsidian.md/download";
/** Kabuğun "Obsidian kurulu değil" hata kodu (shell/src-tauri/src/obsidian.rs NOT_INSTALLED). */
export const OBSIDIAN_MISSING = "OBSIDIAN_YOK";

/** Obsidian vault adı = vault klasörünün adı: son klasör adı (sondaki ayraç yok sayılır). */
export function vaultFolderName(vaultRoot: string | null | undefined): string {
  const parts = (vaultRoot ?? "").trim().split(/[\\/]+/).filter(Boolean);
  const last = parts.length ? parts[parts.length - 1] : "";
  return /^[A-Za-z]:$/.test(last) ? "" : last; // "C:\" kök sürücü vault adı olamaz
}

/**
 * Projenin kart notu: kart adı = dosya adı (`projeler/<Ad>/<Ad>.md` ya da eski tek dosya `projeler/<Ad>.md`).
 * Klasör düzeni karttan bilinmediği için yalnız not ADI verilir: Obsidian bağlantı gibi çözer, olmayan yolu uydurup
 * boş not yaratmaz. Ad yol ayırıcı içeriyorsa null (kart adı olamaz).
 */
export function projectNoteName(name: string): string | null {
  const n = name.trim();
  return n && !/[\\/:]/.test(n) ? n : null;
}

/** Kabuk ve daemon ile aynı yasak klasörler (her derinlikte; `özel` yazımı da). */
const DENIED = new Set(["ozel", ".depolar"]);

/** Daemon'un verdiği kart yolu (`projeler/<Ad>/<Ad>`, vault köküne göreli) güvenli mi: savunma katmanı. */
export function safeCardPath(path: string | null | undefined): string | null {
  if (!path || path.length > 500 || path.startsWith("/") || /[\\:]/.test(path)
    || [...path].some((c) => c.charCodeAt(0) < 32 || c.charCodeAt(0) === 127)) return null;
  const parts = path.split("/");
  const bad = (p: string) => !p || p === "." || p === ".." || p.trim() !== p || p.endsWith(".")
    || DENIED.has(p.toLowerCase().replace(/ö/g, "o"));
  return parts.some(bad) ? null : path;
}

/**
 * Obsidian'a gidecek not: daemon kart yolunu verdiyse o (aynı adlı başka not karışmaz, kart taşınınca yeni yol
 * daemon'dan gelir); vermediyse (eski daemon ya da süzgeçten geçmeyen yol) not ADI.
 */
export function projectNote(project: { name: string; card_path?: string | null }): string | null {
  return safeCardPath(project.card_path) ?? projectNoteName(project.name);
}

export function obsidianErrorText(message: string): { text: string; missing: boolean } {
  if (message.includes(OBSIDIAN_MISSING)) {
    return { text: "Obsidian kurulu görünmüyor. İndirme sayfasından kurabilirsin.", missing: true };
  }
  return { text: message || "Obsidian açılamadı", missing: false };
}

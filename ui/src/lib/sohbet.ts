// 0.5.0 Sohbet Geçmişi yardımcıları: TR/EN metinler, kod bloğu ayrıştırma, biçimleme, filtre aralığı.
import { uiLang } from "./dil";

export interface SohbetCopy {
  readonly baslik: string;
  readonly altBaslik: string;
  readonly arama: string;
  readonly aramaIpucu: string;
  readonly saglayici: string;
  readonly tumSaglayicilar: string;
  readonly proje: string;
  readonly tumProjeler: string;
  readonly tarih: string;
  readonly tumTarihler: string;
  readonly son7: string;
  readonly son30: string;
  readonly son90: string;
  readonly sira: string;
  readonly yenidenEskiye: string;
  readonly eskidenYeniye: string;
  readonly yukleniyor: string;
  readonly yukleniyorMesaj: string;
  readonly bosBaslik: string;
  readonly bosIpucu: string;
  readonly bosArama: string;
  readonly bosAramaIpucu: string;
  readonly hataListe: string;
  readonly hataOku: string;
  readonly hataDurum: string;
  readonly dahaFazla: string;
  readonly dahaFazlaMesaj: string;
  readonly mesajYok: string;
  readonly secimBaslik: string;
  readonly secimIpucu: string;
  readonly simdiTara: string;
  readonly geriDoldur: string;
  readonly taraniyor: string;
  readonly arsivAcik: string;
  readonly arsivKapali: string;
  readonly saklamaGun: string;
  readonly enFazlaGb: string;
  readonly sinirGun: (n: number) => string;
  readonly sinirGb: (n: number) => string;
  readonly sinirUygula: string;
  readonly ayarlar: string;
  readonly sil: string;
  readonly silBaslik: string;
  readonly silOnay: (baslik: string) => string;
  readonly silAciklama: string;
  readonly vazgec: string;
  readonly silindi: string;
  readonly disaAktar: string;
  readonly disaAktarJson: string;
  readonly disaAktarMd: string;
  readonly hedefKlasor: string;
  readonly aktarildi: (yol: string) => string;
  readonly aktarilamadi: string;
  readonly silinemedi: string;
  readonly oturumSayisi: (n: number) => string;
  readonly mesajSayisi: (n: number) => string;
  readonly aracSayisi: (n: number) => string;
  readonly tur: string;
  readonly mesaj: string;
  readonly aracCagrisi: string;
  readonly aracSonucu: string;
  readonly dusunme: string;
  readonly girdi: string;
  readonly cikti: string;
  readonly token: string;
  readonly maliyet: string;
  readonly sirlarMaskeli: string;
  readonly desteklenmiyor: string;
  readonly tumu: string;
  readonly sonIcerAlma: string;
  readonly hamBoyut: string;
  readonly silOnayDugme: string;
  readonly siliniyor: string;
  readonly kaynakYok: string;
  readonly locale: string;
  readonly rolKullanici: string;
  readonly rolAjan: string;
  readonly rolArac: string;
  readonly arac: string;
  readonly kod: string;
  readonly adsizOturum: string;
  readonly oncekiMesajlar: string;
  readonly kisaltildi: string;
  readonly kimlik: string;
  readonly baslangic: string;
  readonly bitis: string;
}

export const SOHBET_TR: SohbetCopy = {
  baslik: "Sohbet Geçmişi",
  altBaslik: "Tüm sağlayıcılardaki oturumların ham ve normalize kaydı; arayın, okuyun, dışa aktarın.",
  arama: "Sohbetlerde ara",
  aramaIpucu: "Başlık ve mesajlarda ara",
  saglayici: "Sağlayıcı",
  tumSaglayicilar: "Tüm sağlayıcılar",
  proje: "Proje",
  tumProjeler: "Tüm projeler",
  tarih: "Tarih",
  tumTarihler: "Tüm zamanlar",
  son7: "Son 7 gün",
  son30: "Son 30 gün",
  son90: "Son 90 gün",
  sira: "Sıralama",
  yenidenEskiye: "Yeniden eskiye",
  eskidenYeniye: "Eskiden yeniye",
  yukleniyor: "Sohbetler yükleniyor",
  yukleniyorMesaj: "Mesajlar yükleniyor",
  bosBaslik: "Henüz arşivde sohbet yok",
  bosIpucu: "Şimdi tara düğmesiyle Claude, Codex, OpenCode ve Purrdesk oturumlarını geriye dönük içe alabilirsin.",
  bosArama: "Aramaya uyan sohbet yok",
  bosAramaIpucu: "Farklı bir sözcük dene ya da süzgeçleri gevşet.",
  hataListe: "Sohbet listesi okunamadı",
  hataOku: "Oturum okunamadı",
  hataDurum: "Arşiv durumu okunamadı",
  dahaFazla: "Daha fazla",
  dahaFazlaMesaj: "Daha fazla mesaj",
  mesajYok: "Bu oturumda mesaj yok",
  secimBaslik: "Bir sohbet seç",
  secimIpucu: "Soldaki listeden bir oturuma tıklayınca konuşma burada açılır.",
  simdiTara: "Şimdi tara",
  geriDoldur: "Geri doldur",
  taraniyor: "Taranıyor…",
  arsivAcik: "Arşiv açık",
  arsivKapali: "Arşiv kapalı",
  saklamaGun: "Saklama (gün, 0=sınırsız)",
  enFazlaGb: "En fazla (GB, 0=sınırsız)",
  sinirGun: (n) => `${n} günden eski sohbetler arşivden kalıcı olarak silinir. Emin misin?`,
  sinirGb: (n) => `Arşiv ${n} GB'ı aşınca en eski sohbetler kalıcı olarak silinir. Emin misin?`,
  sinirUygula: "Uygula",
  ayarlar: "Arşiv ayarları",
  sil: "Sil",
  silBaslik: "Sohbeti sil",
  silOnay: (baslik) => `“${baslik}” sohbeti arşivden silinsin mi?`,
  silAciklama: "SQLite kaydı, ham dosya ve arama dizini silinir; bu işlem geri alınamaz.",
  vazgec: "Vazgeç",
  silindi: "Sohbet silindi",
  disaAktar: "Dışa aktar",
  disaAktarJson: "JSON",
  disaAktarMd: "Markdown",
  hedefKlasor: "Hedef klasör (tam yol; boşsa varsayılan)",
  aktarildi: (yol) => `Dışa aktarıldı: ${yol}`,
  aktarilamadi: "Dışa aktarılamadı",
  silinemedi: "Sohbet silinemedi",
  oturumSayisi: (n) => `${n} oturum`,
  mesajSayisi: (n) => `${n} mesaj`,
  aracSayisi: (n) => `${n} araç`,
  tur: "rol",
  mesaj: "mesaj",
  aracCagrisi: "Araç çağrısı",
  aracSonucu: "Araç sonucu",
  dusunme: "Düşünme",
  girdi: "Girdi",
  cikti: "Çıktı",
  token: "token",
  maliyet: "tahmini maliyet",
  sirlarMaskeli: "Sırlar *** ile maskelenir",
  desteklenmiyor: "desteklenmiyor",
  tumu: "Tümü",
  sonIcerAlma: "Son içe alma",
  hamBoyut: "Ham arşiv",
  silOnayDugme: "Sil",
  siliniyor: "Siliniyor…",
  kaynakYok: "kaynak dosya silinmiş",
  locale: "tr-TR",
  rolKullanici: "Kullanıcı",
  rolAjan: "Ajan",
  rolArac: "Araç",
  arac: "araç",
  kod: "kod",
  adsizOturum: "Adsız oturum",
  oncekiMesajlar: "Önceki mesajlar",
  kisaltildi: "Tek mesaj çok büyük olduğu için kısaltıldı",
  kimlik: "Kimlik",
  baslangic: "Başlangıç",
  bitis: "Bitiş",
};

export const SOHBET_EN: SohbetCopy = {
  baslik: "Chat History",
  altBaslik: "Raw and normalized archive of sessions from every provider; search, read and export.",
  arama: "Search chats",
  aramaIpucu: "Search titles and messages",
  saglayici: "Provider",
  tumSaglayicilar: "All providers",
  proje: "Project",
  tumProjeler: "All projects",
  tarih: "Date",
  tumTarihler: "All time",
  son7: "Last 7 days",
  son30: "Last 30 days",
  son90: "Last 90 days",
  sira: "Order",
  yenidenEskiye: "Newest first",
  eskidenYeniye: "Oldest first",
  yukleniyor: "Loading chats",
  yukleniyorMesaj: "Loading messages",
  bosBaslik: "No chats archived yet",
  bosIpucu: "Use Scan now to backfill Claude, Codex, OpenCode and Purrdesk sessions.",
  bosArama: "No chats match your search",
  bosAramaIpucu: "Try another word or loosen the filters.",
  hataListe: "Could not load chat list",
  hataOku: "Could not load session",
  hataDurum: "Could not load archive status",
  dahaFazla: "Load more",
  dahaFazlaMesaj: "Load more messages",
  mesajYok: "No messages in this session",
  secimBaslik: "Select a chat",
  secimIpucu: "Pick a session on the left to read the conversation here.",
  simdiTara: "Scan now",
  geriDoldur: "Backfill",
  taraniyor: "Scanning…",
  arsivAcik: "Archive on",
  arsivKapali: "Archive off",
  saklamaGun: "Retention (days, 0=unlimited)",
  enFazlaGb: "Max size (GB, 0=unlimited)",
  sinirGun: (n) => `Chats older than ${n} day${n === 1 ? "" : "s"} will be permanently deleted from the archive. Are you sure?`,
  sinirGb: (n) => `When the archive is over ${n} GB, the oldest chats will be permanently deleted. Are you sure?`,
  sinirUygula: "Apply",
  ayarlar: "Archive settings",
  sil: "Delete",
  silBaslik: "Delete chat",
  silOnay: (baslik) => `Delete “${baslik}” from the archive?`,
  silAciklama: "The SQLite record, raw file and search index are removed; this cannot be undone.",
  vazgec: "Cancel",
  silindi: "Chat deleted",
  disaAktar: "Export",
  disaAktarJson: "JSON",
  disaAktarMd: "Markdown",
  hedefKlasor: "Target folder (absolute; default when empty)",
  aktarildi: (yol) => `Exported: ${yol}`,
  aktarilamadi: "Export failed",
  silinemedi: "Could not delete chat",
  oturumSayisi: (n) => `${n} sessions`,
  mesajSayisi: (n) => `${n} messages`,
  aracSayisi: (n) => `${n} tools`,
  tur: "role",
  mesaj: "message",
  aracCagrisi: "Tool call",
  aracSonucu: "Tool result",
  dusunme: "Thinking",
  girdi: "Input",
  cikti: "Output",
  token: "tokens",
  maliyet: "est. cost",
  sirlarMaskeli: "Secrets are masked with ***",
  desteklenmiyor: "unsupported",
  tumu: "All",
  sonIcerAlma: "Last ingest",
  hamBoyut: "Raw archive",
  silOnayDugme: "Delete",
  siliniyor: "Deleting…",
  kaynakYok: "source file removed",
  locale: "en-GB",
  rolKullanici: "User",
  rolAjan: "Agent",
  rolArac: "Tool",
  arac: "tool",
  kod: "code",
  adsizOturum: "Untitled session",
  oncekiMesajlar: "Load earlier messages",
  kisaltildi: "Message was truncated because it exceeds the size budget",
  kimlik: "ID",
  baslangic: "Started",
  bitis: "Ended",
};

export function sohbetCopy(lang?: string): SohbetCopy {
  const l = lang ?? uiLang();
  return l.toLowerCase().startsWith("en") ? SOHBET_EN : SOHBET_TR;
}

export type TextBlock =
  | { kind: "text"; value: string }
  | { kind: "code"; lang: string; value: string };

/** Metni ``` dil\n...\n``` bloklarına ayırır; kapanmamış çit düz metin sayılır. HTML yorumlanmaz. */
export function splitCodeBlocks(text: string): TextBlock[] {
  const out: TextBlock[] = [];
  let plain: string[] = [];
  let code: { lang: string; mark: string; indent: number; lines: string[] } | null = null;
  const flush = () => {
    const value = plain.join("\n");
    if (value.trim()) out.push({ kind: "text", value });
    plain = [];
  };
  for (const line of text.replace(/\r\n?/g, "\n").split("\n")) {
    if (code) {
      const end = /^\s*(`{3,}|~{3,})\s*$/.exec(line);
      if (end && end[1][0] === code.mark[0] && end[1].length >= code.mark.length) {
        out.push({ kind: "code", lang: code.lang, value: code.lines.join("\n") });
        code = null;
      } else {
        // Liste içindeki girintili çit: kod kendi girintisiyle değil, çitinkine göre yazılır.
        const pad = /^ */.exec(line)![0].length;
        code.lines.push(line.slice(Math.min(pad, code.indent)));
      }
      continue;
    }
    const open = /^( *)(`{3,}|~{3,})\s*([^`]*)$/.exec(line);
    if (open) {
      flush();
      code = { lang: open[3].trim().slice(0, 24), mark: open[2], indent: open[1].length, lines: [] };
    } else plain.push(line);
  }
  // Kapanmamış çit (yanıt sürüyor ya da kesilmiş): kalanı koddur.
  if (code) out.push({ kind: "code", lang: code.lang, value: code.lines.join("\n") });
  else flush();
  return out.length ? out : [{ kind: "text", value: "" }];
}

export function formatBytes(n: number | null | undefined): string {
  if (!n || n <= 0) return "0 B";
  if (n < 1024) return `${n} B`;
  if (n < 1024 ** 2) return `${(n / 1024).toFixed(1)} KB`;
  if (n < 1024 ** 3) return `${(n / 1024 ** 2).toFixed(1)} MB`;
  return `${(n / 1024 ** 3).toFixed(2)} GB`;
}

export function formatTokens(n: number | null | undefined): string {
  if (!n || n <= 0) return "0";
  if (n < 1000) return String(n);
  if (n < 1_000_000) return `${(n / 1000).toFixed(1)}K`;
  return `${(n / 1_000_000).toFixed(2)}M`;
}

export function formatCost(v: number | null | undefined): string {
  if (v == null || !Number.isFinite(v)) return "";
  if (v === 0) return "$0";
  if (v < 0.01) return `$${v.toFixed(4)}`;
  return `$${v.toFixed(2)}`;
}

export function formatWhen(ms: number | null | undefined, locale = "tr-TR"): string {
  if (!ms || ms <= 0) return "";
  try {
    return new Date(ms).toLocaleString(locale, {
      year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit",
    });
  } catch {
    return new Date(ms).toISOString().slice(0, 16).replace("T", " ");
  }
}

export function formatClock(ms: number | null | undefined, locale = "tr-TR", seconds = true): string {
  if (!ms || ms <= 0) return "";
  try {
    return new Date(ms).toLocaleTimeString(locale, { hour: "2-digit", minute: "2-digit", ...(seconds ? { second: "2-digit" } : {}) });
  } catch {
    return "";
  }
}

/** Gün süzgeci → `since` (ms). 0 = tüm zamanlar. */
/** Yeni sınır eskisinden sıkıysa kayıt silebilir: önce sorulur (0 = sınırsız). */
export function tightensLimit(current: number, next: number): boolean {
  return next > 0 && (current <= 0 || next < current);
}

export function sinceDays(days: number, now: number = Date.now()): number | undefined {
  return days > 0 ? now - days * 86_400_000 : undefined;
}

export function snippetText(parts: readonly { text: string; hit: boolean }[]): string {
  return parts.map((p) => p.text).join("");
}

export function messagePreview(m: { kind: string; text?: string; tool_name?: string | null; tool_output_text?: string | null }): string {
  if (m.kind === "tool_call") return `${m.tool_name ?? ""} ${m.text ?? ""}`.trim();
  if (m.kind === "tool_result") return (m.tool_output_text ?? m.text ?? "").replace(/\s+/g, " ").slice(0, 120);
  if (m.kind === "thinking") return (m.text ?? "").replace(/\s+/g, " ").slice(0, 120);
  return (m.text ?? "").replace(/\s+/g, " ").slice(0, 120);
}

export const MESSAGE_PAGE = 200;

/** Mesaj penceresi başlangıcı: vurgulu idx'in sayfasını (200'lük) getirir; idx=250 → 200, idx=50 → 0. */
export function messagePageStart(idx: number): number {
  return idx > 0 ? Math.max(0, Math.floor(idx / MESSAGE_PAGE) * MESSAGE_PAGE) : 0;
}

/** Mesaj sayfalarını idx'e göre birleştirir; çakışan/duplike idx'ler tek kez kalır. */
export function mergeMessages<T extends { idx: number }>(...pages: readonly (readonly T[])[]): T[] {
  const map = new Map<number, T>();
  for (const page of pages) for (const m of page) map.set(m.idx, m);
  return [...map.values()].sort((a, b) => a.idx - b.idx);
}

/** Başlık: etiket biçimli parçaları atar; boşsa dile göre "Adsız oturum"/"Untitled session". */
export function chatTitle(s: { title?: string | null }, copy: SohbetCopy): string {
  const raw = (s.title ?? "").replace(/<[^>]{1,40}>/g, " ").replace(/\s+/g, " ").trim();
  return raw || copy.adsizOturum;
}

/** Y9: 4 MB bütçe kırpmasında ara mesajlar kaybolmasın diye önceki-sayfa imleci. */
export interface PrevGap {
  next: number;      // doldurulacak boşluğun sıradaki offset'i
  end: number;       // boşluğun üst sınırı (eski en küçük yüklü offset)
  prevStart: number; // boşluk dolunca geri dönülecek yeni alt sınır
}

export function prevPageRequest(end: number, gap: PrevGap | null): { offset: number; limit: number } | null {
  if (gap) {
    const limit = Math.min(MESSAGE_PAGE, gap.end - gap.next);
    return limit > 0 ? { offset: gap.next, limit } : null;
  }
  if (end <= 0) return null;
  const start = Math.max(0, end - MESSAGE_PAGE);
  return { offset: start, limit: end - start };
}

export function prevPageAdvance(end: number, gap: PrevGap | null, reqOffset: number, reqLimit: number, got: number): {
  end: number; gap: PrevGap | null;
} {
  if (gap) {
    const next = gap.next + got;
    if (got <= 0 || next >= gap.end) return { end: gap.prevStart, gap: null };
    return { end, gap: { ...gap, next } };
  }
  if (got >= reqLimit) return { end: reqOffset, gap: null };
  if (got <= 0) return { end: reqOffset, gap: null };
  return { end, gap: { next: reqOffset + got, end, prevStart: reqOffset } };
}

/** T3-5: sayfa yanıtlarındaki `truncated` bayrağını birleştirir (biri bile kırptıysa uyarı kalır). */
export function combineTruncated(prev: boolean | null | undefined, next: boolean | null | undefined): boolean {
  return Boolean(prev || next);
}

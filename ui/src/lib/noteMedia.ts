// Paket C: Not medyası istemci yardımcıları — yerel imzalı URL birleştirme, ön-denetim ve akış yükleme.
import { getDaemonInfo } from "./daemon";
import type { NoteMediaKind } from "./protocol.gen";

export const ALLOWED_MEDIA_ACCEPT =
  "image/png,image/jpeg,image/gif,image/webp,video/mp4,video/webm,.png,.jpg,.jpeg,.gif,.webp,.mp4,.webm";

export const ALLOWED_MEDIA_MIMES = new Set([
  "image/png",
  "image/jpeg",
  "image/gif",
  "image/webp",
  "video/mp4",
  "video/webm",
]);

const FORBIDDEN_EXT_RE = /\.(svg|svgz|html|htm|xhtml|xml|js|mjs|cjs)$/i;
const IMAGE_EXT_RE = /\.(png|jpe?g|gif|webp)$/i;
const VIDEO_EXT_RE = /\.(mp4|webm)$/i;

export interface UploadedNoteMedia {
  sha256: string;
  mime: string;
  kind: NoteMediaKind;
  size_bytes: number;
  original_name: string;
  created_at: number;
  url: string;
  url_expires_at: number;
}

/** İstemci tarafı hızlı ön-denetim (kesin doğrulama daemon'da sihirli baytlarla yapılır). */
export function validateDraftFile(file: Pick<File, "name" | "size" | "type">): string | null {
  if (file.size <= 0) return "Boş dosya eklenemez";
  const type = (file.type || "").toLowerCase().trim();
  const name = file.name || "";
  if (FORBIDDEN_EXT_RE.test(name) || type === "image/svg+xml" || type === "text/html" || type === "application/xhtml+xml") {
    return "SVG ve HTML dosyaları güvenlik nedeniyle reddedilir";
  }
  if (type && !ALLOWED_MEDIA_MIMES.has(type)) {
    return "Desteklenmeyen dosya türü (yalnız PNG, JPEG, GIF, WEBP, MP4, WEBM)";
  }
  if (!type && name && !IMAGE_EXT_RE.test(name) && !VIDEO_EXT_RE.test(name)) {
    return "Desteklenmeyen dosya türü (yalnız PNG, JPEG, GIF, WEBP, MP4, WEBM)";
  }
  return null;
}

export function isDraftVideo(file: Pick<File, "name" | "type">): boolean {
  const type = (file.type || "").toLowerCase();
  if (type.startsWith("video/")) return true;
  return VIDEO_EXT_RE.test(file.name || "");
}

/** Daemon'un döndürdüğü göreli imzalı medya yolunu tam yerel HTTP adresine çevirir. */
export function mediaFullUrl(port: number | null, relUrl: string | null | undefined): string | null {
  if (!port || !relUrl) return null;
  if (!relUrl.startsWith("/media/notes/")) return null;
  return `http://127.0.0.1:${port}${relUrl}`;
}

export function formatMediaSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${Math.max(1, Math.round(bytes / 1024))} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

/** Dosyayı ham ikili akışla daemon'a yükler; token yalnız X-Masa-Token başlığında gider (URL'de değil). */
export async function uploadNoteMedia(
  file: File,
  deps: { getInfo?: typeof getDaemonInfo; fetchFn?: typeof fetch } = {},
): Promise<UploadedNoteMedia> {
  const info = await (deps.getInfo ?? getDaemonInfo)();
  if (!info) throw new Error("Daemon bağlantısı yok");
  const fetchFn = deps.fetchFn ?? fetch;
  const fallbackName = file.type === "image/png" ? "pano.png" : file.type === "image/jpeg" ? "pano.jpg" : "medya";
  const name = file.name?.trim() || fallbackName;
  let res: Response;
  try {
    res = await fetchFn(`http://127.0.0.1:${info.port}/api/notes/media`, {
      method: "POST",
      headers: {
        "X-Masa-Token": info.token,
        "X-Masa-Filename": encodeURIComponent(name),
      },
      body: file,
    });
  } catch {
    throw new Error("Daemon'a ulaşılamadı; medya yüklenemedi");
  }
  if (!res.ok) {
    let detail = `Medya yüklenemedi (${res.status})`;
    try {
      const body = (await res.json()) as { detail?: unknown };
      if (typeof body.detail === "string" && body.detail.trim()) detail = body.detail;
    } catch {
      // JSON değilse varsayılan mesaj kalır
    }
    throw new Error(detail);
  }
  return (await res.json()) as UploadedNoteMedia;
}

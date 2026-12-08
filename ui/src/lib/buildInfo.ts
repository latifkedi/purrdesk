// Ayarlar > Sürüm: uygulama sürümü, commit ve derleme tarihi derleme anında (vite.config.ts `define`) gömülür.
// Tanımsızsa (ör. define'sız araç) "bilinmiyor"; arayüz hiçbir durumda çökmez.
declare const __APP_VERSION__: string | undefined;
declare const __GIT_COMMIT__: string | undefined;
declare const __BUILD_DATE__: string | undefined;

export const UNKNOWN = "bilinmiyor";

const read = (f: () => string | undefined): string => {
  try {
    const v = f();
    return typeof v === "string" && v.trim() !== "" ? v.trim() : UNKNOWN;
  } catch {
    return UNKNOWN; // ReferenceError: sabit gömülmemiş
  }
};

export const BUILD = {
  version: read(() => __APP_VERSION__),
  commit: read(() => __GIT_COMMIT__),
  date: read(() => __BUILD_DATE__),
};

/** ISO derleme tarihi → "24.11.2026 09:42"; tanınmayan değer olduğu gibi. */
export function formatBuildDate(iso: string): string {
  const d = new Date(iso);
  if (iso === UNKNOWN || Number.isNaN(d.getTime())) return iso;
  const p = (n: number) => String(n).padStart(2, "0");
  return `${p(d.getDate())}.${p(d.getMonth() + 1)}.${d.getFullYear()} ${p(d.getHours())}:${p(d.getMinutes())}`;
}

/** Panoya kopyalanan tek satır (hata bildirimine yapıştırmak için). */
export function versionText(
  build: { version: string; commit: string; date: string },
  daemon: { daemon: string; protocol: number } | null,
): string {
  const d = daemon ? `daemon ${daemon.daemon} · protokol ${daemon.protocol}` : "daemon bağlantı yok";
  return `Purrdesk ${build.version} (${build.commit}) · derleme ${formatBuildDate(build.date)} · ${d}`;
}

/** Panoya yazar: Clipboard API yoksa ya da reddederse gizli textarea + execCommand; ikisi de olmazsa false. */
export async function copyText(text: string): Promise<boolean> {
  try {
    if (typeof navigator !== "undefined" && navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(text);
      return true;
    }
  } catch {
    // aşağıdaki yedek yol
  }
  try {
    if (typeof document === "undefined") return false;
    const ta = document.createElement("textarea");
    ta.value = text;
    ta.setAttribute("readonly", "");
    ta.style.position = "fixed";
    ta.style.opacity = "0";
    document.body.appendChild(ta);
    ta.select();
    const ok = document.execCommand("copy");
    ta.remove();
    return ok;
  } catch {
    return false;
  }
}

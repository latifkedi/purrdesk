// Paket C: Not medyası istemci yardımcıları, bileşen SSR (çevrimdışı/video/lightbox) ve dar CSP denetimi.
import { readFileSync } from "node:fs";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { formatMediaSize, isDraftVideo, mediaFullUrl, uploadNoteMedia, validateDraftFile } from "./noteMedia";
import type { NoteMedia } from "./protocol.gen";
import {
  MediaLightbox,
  NoteMediaTile,
  captureVideoPlayback,
  restoreVideoPlayback,
  videoRefreshDelayMs,
} from "../views/notes/NoteMediaParts";

const SHA = "a".repeat(64);
const sampleMedia = (over: Partial<NoteMedia> = {}): NoteMedia => ({
  id: 1,
  sha256: SHA,
  mime: "image/png",
  kind: "image",
  size_bytes: 2048,
  original_name: "Çalışma ödevi ş.png",
  created_at: 1763250000000,
  position: 0,
  url: `/media/notes/${SHA}?exp=1999999999&sig=${"b".repeat(64)}`,
  url_expires_at: 1999999999000,
  ...over,
});

describe("validateDraftFile ve yardımcılar", () => {
  it("izinli resim/video türlerini ve Türkçe adları kabul eder", () => {
    expect(validateDraftFile({ name: "Çalışma ödevi ş.png", size: 120, type: "image/png" })).toBeNull();
    expect(validateDraftFile({ name: "klip 1.mp4", size: 4096, type: "video/mp4" })).toBeNull();
    expect(validateDraftFile({ name: "anim.webp", size: 500, type: "image/webp" })).toBeNull();
    expect(isDraftVideo({ name: "klip.webm", type: "" })).toBe(true);
    expect(isDraftVideo({ name: "foto.png", type: "image/png" })).toBe(false);
  });

  it("0 bayt, SVG ve HTML dosyalarını reddeder", () => {
    expect(validateDraftFile({ name: "bos.png", size: 0, type: "image/png" })).toMatch(/Boş/);
    expect(validateDraftFile({ name: "xss.svg", size: 64, type: "image/svg+xml" })).toMatch(/SVG ve HTML/);
    expect(validateDraftFile({ name: "sayfa.html", size: 64, type: "text/html" })).toMatch(/SVG ve HTML/);
    expect(validateDraftFile({ name: "gizli.svg", size: 64, type: "" })).toMatch(/SVG ve HTML/);
    expect(validateDraftFile({ name: "belge.pdf", size: 64, type: "application/pdf" })).toMatch(/Desteklenmeyen/);
  });

  it("mediaFullUrl yalnız yerel /media/notes/ yolunu kabul eder", () => {
    expect(mediaFullUrl(8770, `/media/notes/${SHA}?exp=1&sig=2`)).toBe(`http://127.0.0.1:8770/media/notes/${SHA}?exp=1&sig=2`);
    expect(mediaFullUrl(null, `/media/notes/${SHA}?exp=1&sig=2`)).toBeNull();
    expect(mediaFullUrl(8770, "https://dis.example/a.png")).toBeNull();
    expect(mediaFullUrl(8770, "/api/notes/media")).toBeNull();
    expect(formatMediaSize(500)).toBe("500 B");
    expect(formatMediaSize(2048)).toBe("2 KB");
    expect(formatMediaSize(3 * 1024 * 1024)).toBe("3.0 MB");
  });
});

describe("uploadNoteMedia", () => {
  it("token'ı URL'de değil X-Masa-Token başlığında, Türkçe adı URL-encoded yollar", async () => {
    let seenUrl = "";
    let seenHeaders: Record<string, string> = {};
    const fakeFile = new File([new Uint8Array([0x89, 0x50, 0x4e, 0x47])], "Çalışma ödevi ş.png", { type: "image/png" });
    const out = await uploadNoteMedia(fakeFile, {
      getInfo: async () => ({ port: 8770, token: "gizli-tok" }),
      fetchFn: (async (input: RequestInfo | URL, init?: RequestInit) => {
        seenUrl = String(input);
        seenHeaders = (init?.headers ?? {}) as Record<string, string>;
        return new Response(JSON.stringify({
          sha256: SHA, mime: "image/png", kind: "image", size_bytes: 4,
          original_name: "Çalışma ödevi ş.png", created_at: 1000,
          url: `/media/notes/${SHA}?exp=10&sig=20`, url_expires_at: 10000,
        }), { status: 201, headers: { "Content-Type": "application/json" } });
      }) as typeof fetch,
    });
    expect(seenUrl).toBe("http://127.0.0.1:8770/api/notes/media");
    expect(seenUrl).not.toContain("gizli-tok");
    expect(seenHeaders["X-Masa-Token"]).toBe("gizli-tok");
    expect(decodeURIComponent(seenHeaders["X-Masa-Filename"])).toBe("Çalışma ödevi ş.png");
    expect(out.sha256).toBe(SHA);
  });

  it("daemon kapalıysa ya da 415/507 dönerse anlaşılır Türkçe hata fırlatır", async () => {
    const fakeFile = new File([new Uint8Array([1, 2])], "a.png", { type: "image/png" });
    await expect(uploadNoteMedia(fakeFile, { getInfo: async () => null })).rejects.toThrow("Daemon bağlantısı yok");
    await expect(uploadNoteMedia(fakeFile, {
      getInfo: async () => ({ port: 8770, token: "t" }),
      fetchFn: (async () => new Response(JSON.stringify({ detail: "disk dolu: medya kaydedilemedi" }), { status: 507 })) as typeof fetch,
    })).rejects.toThrow("disk dolu");
  });
});

describe("NoteMediaTile ve MediaLightbox (bileşen)", () => {
  it("çevrimiçiyken resim küçük önizleme ve büyütme düğmesi; video controls (autoplay yok)", () => {
    const imgHtml = renderToStaticMarkup(createElement(NoteMediaTile, {
      media: sampleMedia(), port: 8770, conn: "online",
      onOpenImage: () => undefined, onDetach: () => undefined,
    }));
    expect(imgHtml).toContain("<img");
    expect(imgHtml).toContain("Büyüt: Çalışma ödevi ş.png");
    expect(imgHtml).toContain("http://127.0.0.1:8770/media/notes/");

    const vidHtml = renderToStaticMarkup(createElement(NoteMediaTile, {
      media: sampleMedia({ kind: "video", mime: "video/mp4", original_name: "klip.mp4" }),
      port: 8770, conn: "online", onOpenImage: () => undefined, onDetach: () => undefined,
    }));
    expect(vidHtml).toContain("<video");
    expect(vidHtml).toContain("controls");
    expect(vidHtml.toLowerCase()).not.toContain("autoplay");
  });

  it("daemon kapalıyken çökmez, önizleme yerinde 'Yüklenemedi' gösterir", () => {
    const html = renderToStaticMarkup(createElement(NoteMediaTile, {
      media: sampleMedia(), port: 8770, conn: "offline",
      onOpenImage: () => undefined, onDetach: () => undefined,
    }));
    expect(html).toContain("Yüklenemedi");
    expect(html).not.toContain("<img");
    expect(html).not.toContain("<video");
  });

  it("MediaLightbox mevcut Dialog ile modal açılır", () => {
    const html = renderToStaticMarkup(createElement(MediaLightbox, {
      item: { media: sampleMedia(), url: `http://127.0.0.1:8770/media/notes/${SHA}?exp=1&sig=2` },
      onClose: () => undefined,
    }));
    expect(html).toContain('role="dialog"');
    expect(html).toContain('aria-modal="true"');
    expect(html).toContain("Çalışma ödevi ş.png");
    expect(html).toContain("Kapat");
  });
});

describe("Tauri CSP medya sınırı", () => {
  it("img-src ve media-src en dar yerel kaynaklarla sınırlıdır", () => {
    const conf = JSON.parse(readFileSync(new URL("../../../shell/src-tauri/tauri.conf.json", import.meta.url), "utf8")) as {
      app: { security: { csp: string } };
    };
    const csp = conf.app.security.csp;
    expect(csp).toContain("img-src 'self' data: blob: http://127.0.0.1:*");
    expect(csp).toContain("media-src 'self' blob: http://127.0.0.1:*");
    expect(csp).not.toContain("https:");
  });
});

describe("NoteMediaTile video imza yenileme durumu (DÜŞÜK-5)", () => {
  it("yenileme öncesi oynatma konumunu ve durumunu yakalar, loadedmetadata'da geri yükler", () => {
    let playCalled = 0;
    const video = {
      currentTime: 42.5,
      duration: 120,
      paused: false,
      ended: false,
      play: () => {
        playCalled += 1;
        return Promise.resolve();
      },
    };
    const saved = captureVideoPlayback(video, null);
    expect(saved).toEqual({ time: 42.5, playing: true });

    // Yeni src sonrası tarayıcı currentTime'ı sıfırlar; loadedmetadata'da geri yüklenir
    video.currentTime = 0;
    video.paused = true;
    restoreVideoPlayback(video, saved);
    expect(video.currentTime).toBe(42.5);
    expect(playCalled).toBe(1);

    // Duraklatılmış video yeniden başlatılmaz ama konumu korunur
    const pausedVideo = {
      currentTime: 18,
      duration: 60,
      paused: true,
      ended: false,
      play: () => {
        playCalled += 1;
        return Promise.resolve();
      },
    };
    const savedPaused = captureVideoPlayback(pausedVideo, null);
    expect(savedPaused).toEqual({ time: 18, playing: false });
    pausedVideo.currentTime = 0;
    restoreVideoPlayback(pausedVideo, savedPaused);
    expect(pausedVideo.currentTime).toBe(18);
    expect(playCalled).toBe(1);

    // 403 anında tarayıcı currentTime'ı 0'a çekse bile son bilinen konum yedeği kullanılır
    const resetVideo = { currentTime: 0, duration: 90, paused: true, ended: false };
    expect(captureVideoPlayback(resetVideo, { time: 33, playing: true })).toEqual({ time: 33, playing: true });
  });

  it("videoRefreshDelayMs imza süresinin %80'inde proaktif yenileme süresi hesaplar", () => {
    const now = 1_700_000_000_000;
    expect(videoRefreshDelayMs(now + 300_000, now)).toBe(240_000);
    expect(videoRefreshDelayMs(now + 500, now)).toBe(1000);
    expect(videoRefreshDelayMs(now - 1000, now)).toBeNull();
    expect(videoRefreshDelayMs(null, now)).toBeNull();
    // Çok uzak/yapay tarihlerde 32-bit timer taşması olmasın
    expect(videoRefreshDelayMs(now + 30 * 24 * 3600 * 1000, now)).toBeNull();
  });
});


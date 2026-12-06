// Paket C: Not medyası bileşenleri — taslak önizleme, not galerisi (resim + video) ve Dialog tabanlı lightbox.
import { useEffect, useMemo, useRef, useState } from "react";
import { Film, Image as ImageIcon, X } from "lucide-react";
import { signNoteMedia } from "../../app/actions";
import { Button, Dialog, Icon } from "../../components/ui";
import { formatMediaSize, isDraftVideo, mediaFullUrl } from "../../lib/noteMedia";
import type { NoteMedia } from "../../lib/protocol.gen";
import type { ConnState } from "../../lib/socket";

export interface DraftMediaItem {
  id: string;
  file: File;
  isVideo: boolean;
}

/** Yeni not taslağında seçilen/bırakılan/yapıştırılan dosyaların küçük önizlemesi. */
export function DraftMediaList({
  items,
  onRemove,
  disabled = false,
}: {
  items: readonly DraftMediaItem[];
  onRemove(id: string): void;
  disabled?: boolean;
}) {
  const previews = useMemo(
    () => items.map((item) => ({
      id: item.id,
      url: !item.isVideo && typeof URL !== "undefined" && typeof URL.createObjectURL === "function"
        ? URL.createObjectURL(item.file)
        : null,
    })),
    [items],
  );

  useEffect(() => () => {
    if (typeof URL === "undefined" || typeof URL.revokeObjectURL !== "function") return;
    for (const p of previews) {
      if (p.url) URL.revokeObjectURL(p.url);
    }
  }, [previews]);

  if (items.length === 0) return null;
  const urlById = new Map(previews.map((p) => [p.id, p.url]));

  return (
    <div className="note-draft-media" role="list" aria-label="Eklenecek medya">
      {items.map((item) => {
        const preview = urlById.get(item.id);
        return (
          <div key={item.id} className="note-draft-chip" role="listitem">
            {preview ? (
              <img className="note-draft-thumb" src={preview} alt={item.file.name || "Resim önizleme"} />
            ) : (
              <span className="note-draft-icon" aria-hidden="true">
                <Icon as={item.isVideo ? Film : ImageIcon} size={16} />
              </span>
            )}
            <span className="note-draft-meta">
              <span className="note-draft-name" title={item.file.name}>{item.file.name || "medya"}</span>
              <span className="meta faint">{formatMediaSize(item.file.size)}</span>
            </span>
            <button
              type="button"
              className="note-media-remove"
              disabled={disabled}
              aria-label={`${item.file.name || "medya"} taslaktan kaldır`}
              title="Kaldır"
              onClick={() => onRemove(item.id)}
            >
              <Icon as={X} size={12} />
            </button>
          </div>
        );
      })}
    </div>
  );
}

export interface VideoPlayback {
  time: number;
  playing: boolean;
}

interface VideoLike {
  currentTime: number;
  paused: boolean;
  ended: boolean;
  play?(): Promise<void> | void;
}

/** İmza yenilemeden önce konum ve oynatma durumunu yakalar; tarayıcı konumu 0'a çektiyse son bilinen yedeği kullanır. */
export function captureVideoPlayback(video: VideoLike, previous: VideoPlayback | null): VideoPlayback {
  if (video.currentTime > 0) return { time: video.currentTime, playing: !video.paused && !video.ended };
  return previous ?? { time: 0, playing: false };
}

/** Yeni kaynak metadata'sı yüklenince konumu geri koyar; yalnız önceden oynuyorsa yeniden oynatır. */
export function restoreVideoPlayback(video: VideoLike, saved: VideoPlayback | null): void {
  if (!saved) return;
  video.currentTime = saved.time;
  if (saved.playing) void Promise.resolve(video.play?.()).catch(() => undefined);
}

const REFRESH_MAX_WAIT_MS = 24 * 3600 * 1000;

/** İmzanın %80'inde önceden tazeleme gecikmesi (ms); süresi dolmuş/bilinmeyen/çok uzaksa null (32-bit timer taşması yok). */
export function videoRefreshDelayMs(expiresAt: number | null | undefined, now: number): number | null {
  if (typeof expiresAt !== "number") return null;
  const remaining = expiresAt - now;
  if (remaining <= 0 || remaining > REFRESH_MAX_WAIT_MS) return null;
  return Math.max(1000, Math.floor(remaining * 0.8));
}

/** Not kartı içindeki tek medya öğesi: resim (tıklayınca lightbox) ya da video (yerinde controls, autoplay yok). */
export function NoteMediaTile({
  media,
  port,
  conn,
  onOpenImage,
  onDetach,
  onRefreshUrl = signNoteMedia,
}: {
  media: NoteMedia;
  port: number | null;
  conn: ConnState;
  onOpenImage(media: NoteMedia, fullUrl: string): void;
  onDetach(sha256: string): void;
  onRefreshUrl?(sha256: string): Promise<{ url: string; expires_at: number }>;
}) {
  const [overrideRelUrl, setOverrideRelUrl] = useState<string | null>(null);
  const [retriedUrl, setRetriedUrl] = useState<string | null>(null);
  const [brokenUrl, setBrokenUrl] = useState<string | null>(null);
  const [expiresAt, setExpiresAt] = useState<number | null>(media.url_expires_at ?? null);
  const videoRef = useRef<HTMLVideoElement | null>(null);
  const savedRef = useRef<VideoPlayback | null>(null);

  const relUrl = overrideRelUrl ?? media.url ?? null;
  const fullUrl = mediaFullUrl(port, relUrl);
  const offline = conn !== "online";
  const broken = fullUrl !== null && brokenUrl === fullUrl;
  const showBroken = broken || offline || !fullUrl;

  const snapshotVideo = () => {
    if (media.kind === "video" && videoRef.current) {
      savedRef.current = captureVideoPlayback(videoRef.current, savedRef.current);
    }
  };

  // Video: imza süresi dolmadan (%80) sessizce tazele; konum ve oynatma durumu loadedmetadata'da geri yüklenir.
  useEffect(() => {
    if (media.kind !== "video" || offline) return;
    const delay = videoRefreshDelayMs(expiresAt, Date.now());
    if (delay === null) return;
    const timer = setTimeout(() => {
      snapshotVideo();
      onRefreshUrl(media.sha256)
        .then((signed) => {
          setOverrideRelUrl(signed.url);
          setExpiresAt(signed.expires_at);
        })
        .catch(() => undefined);
    }, delay);
    return () => clearTimeout(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [expiresAt, media.kind, media.sha256, offline]);

  const handleError = () => {
    if (!fullUrl) return;
    if (offline) {
      setBrokenUrl(fullUrl);
      return;
    }
    if (retriedUrl !== fullUrl) {
      setRetriedUrl(fullUrl);
      snapshotVideo();
      onRefreshUrl(media.sha256)
        .then((signed) => {
          setOverrideRelUrl(signed.url);
          setExpiresAt(signed.expires_at);
          setBrokenUrl(null);
        })
        .catch(() => setBrokenUrl(fullUrl));
      return;
    }
    setBrokenUrl(fullUrl);
  };

  return (
    <div className="note-media-item" data-kind={media.kind} role="listitem">
      {showBroken ? (
        <div className="note-media-broken" role="status" aria-label={`${media.original_name} yüklenemedi`}>
          <Icon as={media.kind === "video" ? Film : ImageIcon} size={18} />
          <span className="note-media-broken-title">Yüklenemedi</span>
          <span className="meta faint note-media-caption" title={media.original_name}>{media.original_name}</span>
        </div>
      ) : media.kind === "image" ? (
        <button
          type="button"
          className="note-media-thumb-btn"
          aria-label={`Büyüt: ${media.original_name}`}
          title={`${media.original_name} (${formatMediaSize(media.size_bytes)})`}
          onClick={() => onOpenImage(media, fullUrl)}
        >
          <img
            className="note-media-thumb"
            src={fullUrl}
            alt={media.original_name}
            loading="lazy"
            onError={handleError}
          />
        </button>
      ) : (
        <div className="note-media-video-wrap">
          <video
            ref={videoRef}
            className="note-media-video"
            controls
            preload="metadata"
            src={fullUrl}
            aria-label={media.original_name}
            onError={handleError}
            onLoadedMetadata={(e) => {
              if (savedRef.current) {
                restoreVideoPlayback(e.currentTarget, savedRef.current);
                savedRef.current = null;
              }
            }}
          />
          <span className="meta faint note-media-caption" title={media.original_name}>
            {media.original_name} · {formatMediaSize(media.size_bytes)}
          </span>
        </div>
      )}
      <button
        type="button"
        className="note-media-remove"
        aria-label={`${media.original_name} ekini kaldır`}
        title="Eki kaldır (5 sn içinde geri alınabilir)"
        onClick={() => onDetach(media.sha256)}
      >
        <Icon as={X} size={12} />
      </button>
    </div>
  );
}

/** Resim büyük görünümü: mevcut Dialog bileşeniyle Esc ile kapanır ve odak tuzağı sağlar. */
export function MediaLightbox({
  item,
  onClose,
}: {
  item: { media: NoteMedia; url: string } | null;
  onClose(): void;
}) {
  const [failedUrl, setFailedUrl] = useState<string | null>(null);
  const failed = item !== null && failedUrl === item.url;

  return (
    <Dialog
      open={item !== null}
      onClose={onClose}
      title={item?.media.original_name ?? "Görsel"}
      className="note-lightbox"
    >
      {item && (
        <>
          <div className="dialog-body note-lightbox-body">
            {failed ? (
              <div className="note-media-broken" role="status">
                <Icon as={ImageIcon} size={22} />
                <span className="note-media-broken-title">Yüklenemedi</span>
              </div>
            ) : (
              <img
                className="note-lightbox-img"
                src={item.url}
                alt={item.media.original_name}
                onError={() => setFailedUrl(item.url)}
              />
            )}
          </div>
          <div className="dialog-actions">
            <span className="meta faint">
              {item.media.mime} · {formatMediaSize(item.media.size_bytes)}
            </span>
            <span className="note-spacer" />
            <Button variant="ghost" onClick={onClose}>Kapat</Button>
          </div>
        </>
      )}
    </Dialog>
  );
}

export function createDraftItem(file: File): DraftMediaItem {
  const id = `${Date.now()}-${Math.random().toString(36).slice(2, 9)}`;
  return { id, file, isVideo: isDraftVideo(file) };
}

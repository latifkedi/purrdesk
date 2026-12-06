"""W1-D: Antigravity (agy CLI) kota durumu için gerçek kaynak: `~/.gemini/antigravity-cli/log/cli-YYYYMMDD_HHMMSS.log`.

Kota dolunca sunucunun kendi iletisi günlüğe düşer: "Individual quota reached ... Resets in 1h40m22s" (glog satırı
`E1126 00:20:03.25 ...`, yerel saat, yıl yok → yıl dosya adından). Buradan YALNIZ bu satırın zamanı ve süre çıkar;
günlüğün geri kalanı (istem, yanıt, e-posta) okunmaz/saklanmaz. Yüzde kaynağı YOKTUR: değer uydurulmaz.
Salt okuma; hiçbir dosya değiştirilmez.
"""

from __future__ import annotations

import re
import time
from datetime import datetime
from pathlib import Path

from . import protocol as p

LOG_REL = Path(".gemini") / "antigravity-cli" / "log"
MAX_FILES = 12
TAIL_BYTES = 512 * 1024
_NAME_RE = re.compile(r"^cli-(\d{4})(\d{2})(\d{2})_(\d{6})\.log$")
_LINE_RE = re.compile(
    r"^E(\d{2})(\d{2}) (\d{2}):(\d{2}):(\d{2})\.\d+\s.*Individual quota reached.*?Resets in "
    r"(?:(\d+)h)?(?:(\d+)m)?(?:(\d+)s)?")
_MAX_RESET_S = 30 * 24 * 3600


def _line_ts(m: re.Match[str], year: int, file_month: int) -> tuple[int, int] | None:
    mo, d, hh, mi, ss, rh, rm, rs = m.groups()
    mo_i = int(mo)
    yr = year + 1 if file_month == 12 and mo_i == 1 else year - 1 if file_month == 1 and mo_i == 12 else year
    try:
        ts = datetime(yr, mo_i, int(d), int(hh), int(mi), int(ss)).timestamp()
    except ValueError:
        return None
    dur = int(rh or 0) * 3600 + int(rm or 0) * 60 + int(rs or 0)
    if dur <= 0 or dur > _MAX_RESET_S:
        return None
    return int(ts * 1000), int((ts + dur) * 1000)


def scan(home: Path | None = None, now_ms: int | None = None) -> p.AgyQuota:
    now = now_ms if now_ms is not None else int(time.time() * 1000)
    log_dir = (home or Path.home()) / LOG_REL
    try:
        names = sorted((n for n in (f.name for f in log_dir.iterdir()) if _NAME_RE.match(n)), reverse=True)
    except OSError:
        return p.AgyQuota(status="no_source", checked_at=now, reason=f"günlük klasörü yok ({LOG_REL.as_posix()}): "
                          "Antigravity CLI kurulu/çalışmış değil ya da erişilemiyor")
    if not names:
        return p.AgyQuota(status="no_source", checked_at=now, reason="Antigravity CLI günlük dosyası yok")
    activity: int | None = None
    best: tuple[int, int] | None = None
    for name in names[:MAX_FILES]:
        path = log_dir / name
        try:
            st = path.stat()
            activity = int(st.st_mtime * 1000) if activity is None else activity
            with open(path, "rb") as f:
                if st.st_size > TAIL_BYTES:
                    f.seek(st.st_size - TAIL_BYTES)
                text = f.read().decode("utf-8", "replace")
        except OSError:
            continue
        gm = _NAME_RE.match(name)
        year, month = int(gm.group(1)), int(gm.group(2))  # type: ignore[union-attr]
        for line in text.splitlines():
            if "Individual quota reached" not in line:
                continue
            lm = _LINE_RE.match(line)
            hit = _line_ts(lm, year, month) if lm else None
            if hit and (best is None or hit[0] > best[0]):
                best = hit
        if best is not None:
            break  # dosyalar yeniden eskiye: ilk bulunan dosyadaki son satır en güncel
    if best is None:
        return p.AgyQuota(status="no_error_seen", checked_at=now, last_activity_at=activity,
                          reason=f"son {min(len(names), MAX_FILES)} günlükte kota hatası yok; "
                                 "Antigravity kullanım yüzdesi yerel olarak yayımlanmıyor")
    last_err, resets = best
    if resets > now:
        return p.AgyQuota(status="limit_reached", checked_at=now, last_error_at=last_err, resets_at=resets,
                          last_activity_at=activity,
                          reason="kota doldu (sunucu iletisi); sıfırlanma süresi günlükteki 'Resets in' değerinden")
    return p.AgyQuota(status="reset_passed", checked_at=now, last_error_at=last_err, resets_at=resets,
                      last_activity_at=activity,
                      reason="son kota hatasının sıfırlanma süresi geçti; güncel kullanım bilinmiyor")

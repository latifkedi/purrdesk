"""`data/daily-brief.json` okuyucusu (P14b).

Dosya yoksa, bozuksa ya da `protocol/schema/daily_brief.json` şemasına uymuyorsa
hata fırlatmaz, `None` döner. `expires_at` geçmişse ya da tüm piyasalar bayatsa
`stale=True` işaretler.
"""

from datetime import datetime, timezone
import json
import math
import os
import stat
import time
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from .. import protocol as p

MAX_BYTES = 256_000
REQUIRED_KEYS = frozenset({"generated_at", "expires_at", "news", "markets"})
PANEL = "gunluk-bakis"


def _reject_constant(val: str) -> Any:
    raise ValueError(f"geçersiz JSON sabiti: {val}")


def _iso_ms(value: object) -> int | None:
    if not isinstance(value, str) or len(value) < 10 or ("T" not in value and " " not in value):
        return None
    try:
        dt = datetime.fromisoformat(value)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return int(dt.timestamp() * 1000)


def _load(path: Path) -> Any:
    try:
        st = os.lstat(path)
        if not stat.S_ISREG(st.st_mode):  # sembolik bağlantı, dizin, boru: okuma
            return None
        with open(path, "rb") as f:
            raw_bytes = f.read(MAX_BYTES + 1)
        if len(raw_bytes) > MAX_BYTES:
            return None
        return json.loads(raw_bytes.decode("utf-8"), parse_constant=_reject_constant)
    except (OSError, UnicodeDecodeError, ValueError, RecursionError):  # denetim: aşırı iç içe dosya snapshot'ı düşürmesin
        return None


def read_daily_brief(path: Path, now_ms: int | None = None) -> p.DailyBrief | None:
    """`daily-brief.json` dosyasını okur ve doğrular; geçersizse `None` döner."""
    return _validate(_load(path), now_ms)


def read_panel_brief(path: Path, now_ms: int | None = None) -> p.DailyBrief | None:
    """F3-1: toplayıcının `data/panels/gunluk-bakis.json` zarfından ({"panel", "generated_at", "data"})."""
    env = _load(path)
    if not isinstance(env, dict) or env.get("panel") != PANEL:
        return None
    return _validate(env.get("data"), now_ms)


def _validate(data: Any, now_ms: int | None) -> p.DailyBrief | None:
    if not isinstance(data, dict) or set(data.keys()) != REQUIRED_KEYS:
        return None

    gen_ms = _iso_ms(data.get("generated_at"))
    exp_ms = _iso_ms(data.get("expires_at"))
    if gen_ms is None or exp_ms is None:
        return None

    raw_markets = data.get("markets")
    if not isinstance(raw_markets, list):
        return None
    for item in raw_markets:
        if not isinstance(item, dict):
            return None
        for num_key in ("value", "change_pct"):
            val = item.get(num_key)
            if isinstance(val, bool) or not isinstance(val, (int, float)) or not math.isfinite(val):
                return None

    try:
        brief = p.DailyBrief.model_validate({**data, "stale": False})
    except ValidationError:
        return None

    now = int(time.time() * 1000) if now_ms is None else now_ms
    stale = now >= exp_ms or all(m.stale for m in brief.markets)
    return brief.model_copy(update={"stale": stale})


class DailyBriefReader:
    """F3-1: önce toplayıcı panel dosyası, yoksa/geçersizse eski `daily-brief.json` (zamanlanmış görev)."""

    def __init__(self, path: Path, panel_path: Path | None = None) -> None:
        self.path = path
        self.panel_path = panel_path
        self._last: p.DailyBrief | None = None

    def read(self, now_ms: int | None = None) -> p.DailyBrief | None:
        fresh = read_panel_brief(self.panel_path, now_ms=now_ms) if self.panel_path is not None else None
        fresh = fresh or read_daily_brief(self.path, now_ms=now_ms)
        if fresh is not None:
            self._last = fresh
            return fresh
        sts = []
        for path in (self.panel_path, self.path):
            if path is None:
                continue
            try:
                sts.append(path.lstat())
            except FileNotFoundError:
                pass
            except OSError:
                sts.append(None)
        if not sts:
            self._last = None
            return None
        if all(st is not None and not stat.S_ISREG(st.st_mode) for st in sts):
            return None
        if self._last is None:
            return None
        exp_ms = _iso_ms(self._last.expires_at)
        now = int(time.time() * 1000) if now_ms is None else now_ms
        stale = self._last.stale or (exp_ms is not None and now >= exp_ms)
        return self._last.model_copy(update={"stale": stale})

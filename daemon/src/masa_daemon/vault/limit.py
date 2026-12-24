"""`.runtime/limit.json` okuyucusu. K8: uydurmaz; ölçüm saati her zaman yanında, 30 dk'dan eskiyse bayat.

Not (P17): `.runtime/limit.json` yalnız tek hesap için ölçüm taşır; hesap başına limit verisi yoksa
uydurulmaz ve her hesaba ayrı yüzdeler üretilmez.
"""

import json
from pathlib import Path

from .. import protocol as p

STALE_AFTER_MS = 30 * 60 * 1000
MAX_BYTES = 64_000


def _pct(block: object) -> float | None:
    value = block.get("kullanilan") if isinstance(block, dict) else None
    ok = isinstance(value, (int, float)) and not isinstance(value, bool) and 0 <= value < 1e6
    return float(value) if ok else None


def _reset(block: object) -> int | None:
    value = block.get("sifirlanma") if isinstance(block, dict) else None
    ok = isinstance(value, (int, float)) and not isinstance(value, bool) and 0 < value < 1e11
    return int(value * 1000) if ok else None


def is_stale(measured_at: int | None, now_ms: int) -> bool:
    return measured_at is None or now_ms - measured_at > STALE_AFTER_MS


def read_limit(path: Path, now_ms: int) -> p.Limit:
    """Dosya yoksa ya da bozuksa değerler boş ve bayat döner; hata fırlatmaz."""
    try:
        with open(path, "rb") as f:
            data = json.loads(f.read(MAX_BYTES))
        if not isinstance(data, dict):
            raise ValueError
    except (OSError, ValueError):
        return p.Limit(stale=True)
    stamp = data.get("guncelleme")
    ok = isinstance(stamp, (int, float)) and not isinstance(stamp, bool) and 0 <= stamp < 1e11
    measured = int(stamp * 1000) if ok else None
    five, week = _reset(data.get("five_hour")), _reset(data.get("seven_day"))
    return p.Limit(
        five_hour_pct=_pct(data.get("five_hour")), weekly_pct=_pct(data.get("seven_day")),
        five_hour_resets_at=five, weekly_resets_at=week,
        measured_at=measured, stale=is_stale(measured, now_ms))

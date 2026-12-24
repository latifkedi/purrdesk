"""Yerel kullanım toplayıcı: arşive taşınan Codex oturumu sayımdan düşmez."""

import json
import os
from datetime import datetime, timezone
from pathlib import Path

from masa_daemon import local_usage

NOW = 1_800_000_000_000
H = 3600 * 1000


def _iso(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc).isoformat().replace("+00:00", "Z")


def _yaz(path: Path, satirlar: list[dict]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8", newline="\n") as f:
        f.writelines(json.dumps(s) + "\n" for s in satirlar)
    os.utime(path, (NOW / 1000, NOW / 1000))
    return path


def _codex(ts: int, tin: int, tout: int) -> dict:
    return {"type": "event_msg", "timestamp": _iso(ts), "payload": {"type": "token_count", "info": {
        "last_token_usage": {"input_tokens": tin, "output_tokens": tout},
        "total_token_usage": {"input_tokens": tin, "output_tokens": tout}}}}


def _toplam(col: local_usage.LocalUsageCollector, saglayici: str) -> tuple[int, int]:
    rows, _not = col.scan()
    return next(((r.tokens_in, r.tokens_out) for r in rows if (r.provider, r.window) == (saglayici, "5h")), (0, 0))


def test_codex_oturumu_arsivlenince_kullanim_azalmaz(tmp_path: Path) -> None:
    ad = "rollout-2027-01-15T07-00-00-0199a111-2222-7333-8444-555555555555.jsonl"
    f = _yaz(tmp_path / ".codex" / "sessions" / "2027" / "01" / "15" / ad, [
        {"type": "session_meta", "timestamp": _iso(NOW - 2 * H), "payload": {"cwd": "C:/work/proje"}},
        _codex(NOW - H, 500, 40)])
    col = local_usage.LocalUsageCollector(tmp_path, (), now_fn=lambda: NOW)
    assert _toplam(col, "codex") == (500, 40)

    arsiv = tmp_path / ".codex" / "archived_sessions" / ad
    arsiv.parent.mkdir()
    os.replace(f, arsiv)  # `codex` oturumu arşivledi
    assert _toplam(col, "codex") == (500, 40)
    arsiv_kopyasi = f.with_name(ad)
    arsiv_kopyasi.write_bytes(arsiv.read_bytes())  # taşıma sırasında iki yerde birden: bir kez sayılır
    os.utime(arsiv_kopyasi, (NOW / 1000, NOW / 1000))
    assert _toplam(col, "codex") == (500, 40)

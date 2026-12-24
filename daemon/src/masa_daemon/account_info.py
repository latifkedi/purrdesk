"""P26: hesap başı salt-okunur bilgiler: e-posta, kullanım önbelleği, sıradaki uygun hesap, oturum kopyası.

Gizlilik sınırı: `.claude.json` / `auth.json` dosyalarından YALNIZ `oauthAccount.emailAddress`,
`cachedUsageUtilization` yüzdeleri ve id_token yükündeki `email` çıkar. Token, kimlik, oturum içeriği hiçbir
dönüş değerine, günlüğe ya da protokole girmez; okuma boyut sınırlıdır, hata sessizce None döner.
"""

from __future__ import annotations

import base64
import json
import os
import re
import shutil
from collections.abc import Iterable, Mapping
from datetime import datetime
from pathlib import Path
from typing import Any

from . import protocol as p

MAX_JSON_BYTES = 2 * 1024 * 1024  # .claude.json bugün ~160 KB; sınırın üstü okunmaz
USAGE_STALE_MS = 30 * 60 * 1000
_EMAIL_RE = re.compile(r"^[^\s@\x00-\x1f\"<>]{1,128}@[^\s@\x00-\x1f\"<>]{1,128}$")
_SESSION_RE = re.compile(r"^[A-Za-z0-9-]{8,64}$")
_UUID_RE = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", re.IGNORECASE)


def _home(home: Path | None) -> Path:
    return home if home is not None else Path(os.environ.get("USERPROFILE") or Path.home())


def _acc_env(acc: Any) -> Mapping[str, str]:
    return getattr(acc, "env", None) or {}


def claude_config_dir(acc: Any, home: Path | None = None) -> Path:
    """Hesabın Claude ayar dizini. Ortamsız hesap daima ev dizinindeki ~/.claude (daemon'un kendi ortamı değil)."""
    d = _acc_env(acc).get("CLAUDE_CONFIG_DIR")
    return Path(d) if d else _home(home) / ".claude"


def claude_json_path(acc: Any, home: Path | None = None) -> Path:
    """`.claude.json` yeri: CLAUDE_CONFIG_DIR verilmişse onun içinde, yoksa ev dizininde (~/.claude.json)."""
    d = _acc_env(acc).get("CLAUDE_CONFIG_DIR")
    return Path(d) / ".claude.json" if d else _home(home) / ".claude.json"


def codex_home(acc: Any, home: Path | None = None) -> Path:
    d = _acc_env(acc).get("CODEX_HOME")
    return Path(d) if d else _home(home) / ".codex"


def _read_json(path: Path) -> Any:
    try:
        if path.stat().st_size > MAX_JSON_BYTES:
            return None
        with open(path, "rb") as f:
            return json.loads(f.read(MAX_JSON_BYTES + 1))
    except (OSError, ValueError, RecursionError):  # çok derin iç içe JSON RecursionError verir
        return None


def clean_email(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    v = value.strip()
    return v if len(v) <= 254 and _EMAIL_RE.match(v) else None


def _jwt_email(token: Any) -> str | None:
    """id_token yükünü İMZA DOĞRULAMADAN çözer; yalnız `email` alanı döner (token hiçbir yere gitmez)."""
    if not isinstance(token, str) or token.count(".") != 2:
        return None
    part = token.split(".")[1]
    try:
        payload = json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))
    except (ValueError, TypeError, RecursionError):
        return None
    return clean_email(payload.get("email")) if isinstance(payload, dict) else None


def _iso_ms(value: Any) -> int | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        return None
    ms = int(dt.timestamp() * 1000)
    return ms if ms >= 0 else None


def _pct(block: Any) -> float | None:
    v = block.get("utilization") if isinstance(block, dict) else None
    ok = isinstance(v, (int, float)) and not isinstance(v, bool) and 0 <= v <= 1000
    return float(v) if ok else None


def parse_usage(raw: Any, now_ms: int) -> p.AccountUsage | None:
    """`cachedUsageUtilization` → yüzdeler. Sıfırlanma saati geçmişse o pencere 0 sayılır; eski ölçüm bayat."""
    if not isinstance(raw, dict):
        return None
    util = raw.get("utilization")
    if not isinstance(util, dict):
        return None
    fetched = raw.get("fetchedAtMs")
    measured = int(fetched) if isinstance(fetched, (int, float)) and not isinstance(fetched, bool) \
        and 0 <= fetched < 1e14 else None
    five, week = util.get("five_hour"), util.get("seven_day")
    five_pct, week_pct = _pct(five), _pct(week)
    five_reset = _iso_ms(five.get("resets_at")) if isinstance(five, dict) else None
    week_reset = _iso_ms(week.get("resets_at")) if isinstance(week, dict) else None
    # Sıfırlanma geçtiyse 0 bir ölçüm değil varsayımdır: geçmiş saat de atılır ki merge_usage onu "estimated" etiketlesin
    # (resmî yolun quota.official_usage davranışıyla aynı; önceden "ölçülen %0" + geçmiş sıfırlanma saati görünüyordu).
    if five_pct is not None and five_reset is not None and five_reset <= now_ms:
        five_pct, five_reset = 0.0, None
    if week_pct is not None and week_reset is not None and week_reset <= now_ms:
        week_pct, week_reset = 0.0, None
    if five_pct is None and week_pct is None:
        return None
    stale = measured is None or now_ms - measured > USAGE_STALE_MS
    return p.AccountUsage(five_hour_pct=five_pct, weekly_pct=week_pct, five_hour_resets_at=five_reset,
                          weekly_resets_at=week_reset, measured_at=measured, stale=stale)


def read_account_info(acc: Any, now_ms: int, home: Path | None = None) -> tuple[str | None, p.AccountUsage | None]:
    """(e-posta, kullanım). Okunamazsa (None, None); hiçbir koşulda token/kimlik döndürmez."""
    tool = getattr(acc, "tool", None)
    if tool == "claude":
        data = _read_json(claude_json_path(acc, home))
        if not isinstance(data, dict):
            return None, None
        oauth = data.get("oauthAccount")
        email = clean_email(oauth.get("emailAddress")) if isinstance(oauth, dict) else None
        return email, parse_usage(data.get("cachedUsageUtilization"), now_ms)
    if tool == "codex":
        data = _read_json(codex_home(acc, home) / "auth.json")
        tokens = data.get("tokens") if isinstance(data, dict) else None
        return (_jwt_email(tokens.get("id_token")) if isinstance(tokens, dict) else None), None
    return None, None


def usage_peak(usage: p.AccountUsage | None) -> float | None:
    """Hesabın doluluğu: 5 saat ve hafta yüzdelerinin büyüğü (bayat veri de kullanılır; yoksa None)."""
    if usage is None:
        return None
    vals = [v for v in (usage.five_hour_pct, usage.weekly_pct) if v is not None]
    return max(vals) if vals else None


def is_full(acc_id: str, usage: p.AccountUsage | None, switch: Any) -> bool:
    peak = usage_peak(usage)
    return peak is not None and peak >= switch.limit_for(acc_id)


def pick_account(accounts: Iterable[Any], tool: str, start_id: str | None, *,
                 usage: Mapping[str, p.AccountUsage | None], logged_in: Mapping[str, bool | None],
                 switch: Any, exclude: Iterable[str] = (), skip_start: bool = False) -> str | None:
    """Sıradaki uygun hesap: aynı araç, girişi kesin yok olmayan, dolu olmayan, `exclude` dışı.

    `start_id`ten sonraki hesaptan başlayıp listeyi en çok bir tur dolaşır (sonsuz döngü yok). `skip_start`
    değilse başlangıç hesabı uygunsa o döner. Uygun hesap yoksa None (tümü dolu / tek hesap / giriş yok).
    """
    lst = [a for a in accounts if getattr(a, "tool", None) == tool]
    if not lst:
        return None
    ids = [a.id for a in lst]
    banned = set(exclude)
    i0 = ids.index(start_id) if start_id in ids else -1
    order = ids[i0:] + ids[:i0] if i0 >= 0 else ids
    if skip_start and i0 >= 0:
        order = order[1:]
    for aid in order:
        if aid in banned or logged_in.get(aid) is False or is_full(aid, usage.get(aid), switch):
            continue
        return aid
    return None


def project_dir_name(cwd: str | os.PathLike[str]) -> str:
    """Claude Code'un projects/ klasör adı: harf/rakam dışındaki her karakter '-' (C:\\a\\b → C--a-b)."""
    return re.sub(r"[^A-Za-z0-9]", "-", str(cwd))


def copy_session(src_dir: Path, dst_dir: Path, cwd: str | os.PathLike[str], session_id: str) -> bool:
    """Oturum jsonl'ini hedef hesabın aynı projects/<cwd> klasörüne kopyalar (hedefte eski kopya varsa güncellenir).

    Yalnız tek dosya, yalnız geçerli oturum kimliğiyle; yol dışına çıkamaz. Kullanıcı kaynaktaki konuşmayı sürdürdüğü
    için hedefteki eski kopya hep güncellenir; hedefte kaynakta olmayan bir mesaj varsa önce yanına yedeği alınır
    (`<kimlik>.masa-yedek-<zaman>`, Claude'un listesine girmez). Başarılıysa True.
    """
    if not isinstance(session_id, str) or not _SESSION_RE.fullmatch(session_id):
        return False
    name = project_dir_name(cwd)
    src = src_dir / "projects" / name / f"{session_id}.jsonl"
    dst = dst_dir / "projects" / name / f"{session_id}.jsonl"
    try:
        if src.resolve() == dst.resolve():
            return src.is_file()
        if not src.is_file():
            # cwd kodlaması farklı olabilir (kısa yol, büyük/küçük harf): kimlikle tek düzey ara.
            # `claude --resume <id>` oturumu hedef dizinin projects/ altında kimlikle bulur (P26'da denendi).
            found = next((c for c in (src_dir / "projects").glob(f"*/{session_id}.jsonl") if c.is_file()), None)
            if found is None:
                return False
            src = found
        if dst.is_file() and not _is_prefix(dst, src) and _has_own_messages(dst, src):
            shutil.copy2(dst, dst.with_name(f"{session_id}.masa-yedek-{int(dst.stat().st_mtime * 1000)}"))
        dst.parent.mkdir(parents=True, exist_ok=True)
        tmp = dst.with_suffix(".jsonl.masa.tmp")
        try:
            shutil.copyfile(src, tmp)
            os.replace(tmp, dst)
        finally:
            tmp.unlink(missing_ok=True)
        return True
    except OSError:
        return False


def _has_own_messages(mine: Path, other: Path) -> bool:
    """`mine` içinde `other`da olmayan kullanıcı/ajan mesajı var mı (kapanışta yazılan üst veri satırları sayılmaz)."""
    with open(other, "rb") as f:
        known = {hash(line.strip()) for line in f}
    with open(mine, "rb") as f:
        for line in f:
            if hash(line.strip()) in known:
                continue
            try:
                row = json.loads(line)
            except ValueError:
                return True  # okunamayan satır: güvenli taraf
            if not isinstance(row, dict) or row.get("type") in ("user", "assistant"):
                return True
    return False


def _is_prefix(short: Path, full: Path) -> bool:
    """`short` dosyasının tamamı `full`un başıyla aynı mı (eski kopya → güncellenebilir; aynıysa da yeniden kopya zararsız)."""
    n = short.stat().st_size
    if n > full.stat().st_size:
        return False
    with open(short, "rb") as a, open(full, "rb") as b:
        while n > 0:
            ca, cb = a.read(min(n, 1 << 20)), b.read(min(n, 1 << 20))
            if ca != cb or not ca:
                return False
            n -= len(ca)
    return True


# --- P27: oturum dosyası ve bağlam doluluğu ---

CONTEXT_TAIL_BYTES = 512 * 1024  # jsonl'in yalnız sonu okunur
DEFAULT_WINDOW = 200_000
BIG_WINDOW = 1_000_000


def find_session(config_dir: Path, cwd: str | os.PathLike[str], session_id: str) -> Path | None:
    """Hesabın projects/<cwd>/<id>.jsonl dosyası; cwd kodlaması tutmazsa kimlikle tek düzey arar. Yoksa None."""
    if not isinstance(session_id, str) or not _SESSION_RE.fullmatch(session_id):
        return None
    try:
        direct = config_dir / "projects" / project_dir_name(cwd) / f"{session_id}.jsonl"
        if direct.is_file():
            return direct
        return next((c for c in (config_dir / "projects").glob(f"*/{session_id}.jsonl") if c.is_file()), None)
    except OSError:
        return None


def find_codex_session(codex_dir: Path, session_id: str) -> Path | None:
    """Hesabın `sessions/YYYY/AA/GG/rollout-…-<kimlik>.jsonl` dosyası; arşivlenmiş ya da başka hesaptaki oturumda None."""
    if not isinstance(session_id, str) or not _UUID_RE.fullmatch(session_id):
        return None
    try:
        return next((c for c in (codex_dir / "sessions").rglob(f"*{session_id}.jsonl") if c.is_file()), None)
    except OSError:
        return None


def find_latest_session(
    config_dir: Path,
    cwd: str | os.PathLike[str],
    *,
    since_ms: int | None = None,
    exclude: set[str] | None = None,
) -> str | None:
    """Hook gelmemişse aynı çalışma klasöründe `since_ms` sonrası yazılmış en son geçerli Claude oturum kimliği."""
    if not cwd or since_ms is None or since_ms <= 0:
        return None
    proj_dir = config_dir / "projects" / project_dir_name(cwd)
    if not proj_dir.is_dir():
        return None
    cutoff = (since_ms - 5_000) / 1000.0
    banned = exclude or set()
    best: tuple[float, str] | None = None
    try:
        for child in proj_dir.iterdir():
            if child.suffix != ".jsonl" or not child.is_file():
                continue
            sid = child.stem
            if sid in banned or not _SESSION_RE.fullmatch(sid):
                continue
            mtime = child.stat().st_mtime
            if mtime < cutoff:
                continue
            if best is None or mtime > best[0]:
                best = (mtime, sid)
    except OSError:
        return None
    return best[1] if best is not None else None


def _window(model: Any, tokens: int) -> tuple[int, bool]:
    """(pencere, yaklaşık mı). Model adında 1m varsa 1M kesin; 200k'yı aşan kullanım 1M penceredir (yaklaşık)."""
    name = model.lower() if isinstance(model, str) else ""
    if "[1m]" in name or name.endswith("-1m"):
        return BIG_WINDOW, False
    if tokens > DEFAULT_WINDOW:
        return BIG_WINDOW, True
    return DEFAULT_WINDOW, True


def read_context(path: Path) -> tuple[float, bool] | None:
    """Oturum jsonl'indeki son ana (sidechain olmayan) assistant kaydının kullanımından bağlam yüzdesi.

    LLM yok; yalnız `message.usage` sayıları ve `message.model` okunur, içerik okunmaz/saklanmaz. Okunamazsa None.
    """
    try:
        with open(path, "rb") as f:
            size = f.seek(0, os.SEEK_END)
            f.seek(max(0, size - CONTEXT_TAIL_BYTES))
            tail = f.read()
    except OSError:
        return None
    for line in reversed(tail.split(b"\n")):
        if b'"usage"' not in line or b'"assistant"' not in line:
            continue
        try:
            obj = json.loads(line)
        except ValueError:
            continue  # ilk satır yarım olabilir
        if not isinstance(obj, dict) or obj.get("type") != "assistant" or obj.get("isSidechain") is True:
            continue
        msg = obj.get("message")
        usage = msg.get("usage") if isinstance(msg, dict) else None
        if not isinstance(usage, dict):
            continue
        keys = ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")
        vals = [usage.get(k) for k in keys]
        if not any(isinstance(v, int) and not isinstance(v, bool) for v in vals):
            continue
        tokens = sum(v for v in vals if isinstance(v, int) and not isinstance(v, bool) and v > 0)
        window, approx = _window(msg.get("model"), tokens)
        return round(min(100.0, tokens * 100.0 / window), 1), approx
    return None

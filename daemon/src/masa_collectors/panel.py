"""Panel sözleşmesi: `panels/<ad>/panel.toml` + `collect.py` + `schema.json` (docs/gelistirici/paneller.md)."""

import json
import os
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")
PRIVACY = frozenset({"E0", "E1"})  # toplayıcı yalnız herkese açık veri işler (AGENTS §9)
SCHEMA_MAX_BYTES = 64_000


class PanelError(ValueError):
    pass


@dataclass(frozen=True)
class PanelSpec:
    name: str
    title: str
    dir: Path
    interval_s: float
    stale_after_s: float
    timeout_s: float
    privacy: str
    max_bytes: int
    schema: dict[str, Any] = field(default_factory=dict)
    settings: dict[str, Any] = field(default_factory=dict)


def _num(raw: dict[str, Any], key: str, default: float, lo: float, hi: float) -> float:
    v = raw.get(key, default)
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not lo <= v <= hi:
        raise PanelError(f"{key}: {lo:g}-{hi:g} arası sayı olmalı")
    return float(v)


def _inside(path: Path, root: Path) -> bool:
    real, base = os.path.normcase(os.path.realpath(path)), os.path.normcase(os.path.realpath(root))
    return real.startswith(base.rstrip("\\/") + os.sep)


def load_spec(panel_dir: Path, root: Path | None = None) -> PanelSpec:
    """Panel klasörünü doğrular. Ad klasör adıdır; `..`, büyük harf, boşluk ve köke dışarı bağlantı reddedilir."""
    name = panel_dir.name
    if not NAME_RE.match(name):
        raise PanelError("geçersiz panel adı (a-z, 0-9, '-'; en çok 40)")
    root = root or panel_dir.parent
    for part in (panel_dir, panel_dir / "panel.toml", panel_dir / "collect.py", panel_dir / "schema.json"):
        if not _inside(part, root):
            raise PanelError(f"{part.name}: panel kökünün dışına bağlantı")
        if part is not panel_dir and not part.is_file():
            raise PanelError(f"{part.name} yok")
    try:
        raw = tomllib.loads((panel_dir / "panel.toml").read_text(encoding="utf-8"))
        schema_text = (panel_dir / "schema.json").read_bytes()[:SCHEMA_MAX_BYTES + 1]
        schema = json.loads(schema_text.decode("utf-8")) if len(schema_text) <= SCHEMA_MAX_BYTES else None
    except (OSError, UnicodeDecodeError, ValueError) as e:  # TOMLDecodeError ve JSONDecodeError ValueError'dır
        raise PanelError(f"okunamadı: {type(e).__name__}") from None
    if not isinstance(schema, dict):
        raise PanelError("schema.json bir JSON nesnesi olmalı (en çok 64 KB)")
    if raw.get("name", name) != name:
        raise PanelError("panel.toml name klasör adıyla aynı olmalı")
    title = raw.get("title", name)
    if not isinstance(title, str) or not 1 <= len(title) <= 60:
        raise PanelError("title 1-60 karakter olmalı")
    privacy = raw.get("privacy", "E0")
    if privacy not in PRIVACY:
        raise PanelError("privacy yalnız E0 ya da E1 olabilir")
    settings = raw.get("settings", {})
    if not isinstance(settings, dict):
        raise PanelError("settings bir tablo olmalı")
    interval = _num(raw, "interval_s", 900, 10, 86_400)
    return PanelSpec(
        name=name, title=title, dir=panel_dir, privacy=privacy, schema=schema, settings=settings,
        interval_s=interval,
        stale_after_s=_num(raw, "stale_after_s", min(interval * 3, 7 * 86_400), 10, 7 * 86_400),
        timeout_s=_num(raw, "timeout_s", 60, 1, 600),
        max_bytes=int(_num(raw, "max_bytes", 262_144, 1_024, 2_000_000)),
    )


def discover(root: Path) -> tuple[list[PanelSpec], dict[str, str]]:
    """Kökteki panel klasörleri. `_` ve `.` ile başlayanlar (ör. __pycache__) sessizce atlanır."""
    specs: list[PanelSpec] = []
    errors: dict[str, str] = {}
    try:
        entries = sorted(root.iterdir(), key=lambda x: x.name)
    except OSError:
        return [], {}
    for d in entries:
        if d.name.startswith(("_", ".")) or not d.is_dir():
            continue
        try:
            specs.append(load_spec(d, root))
        except PanelError as e:
            errors[d.name[:60]] = str(e)
    return specs, errors


_TYPES: dict[str, tuple[type, ...]] = {
    "object": (dict,), "array": (list,), "string": (str,), "boolean": (bool,),
    "number": (int, float), "integer": (int,), "null": (type(None),),
}


def check(schema: dict[str, Any], value: Any, at: str = "$") -> str | None:
    """JSON Schema'nın küçük alt kümesi: type, enum, required, properties, additionalProperties: false,
    items, minItems, maxItems, maxLength, minimum, maximum. İlk hatayı döner; uyarsa None."""
    t = schema.get("type")
    if t is not None:
        names = t if isinstance(t, list) else [t]
        ok = any(isinstance(value, _TYPES.get(n, ())) and not (n in ("number", "integer") and isinstance(value, bool))
                 for n in names)
        if not ok:
            return f"{at}: tür {t} bekleniyordu"
    if "enum" in schema and value not in schema["enum"]:
        return f"{at}: izinli değerlerden değil"
    if isinstance(value, dict):
        for key in schema.get("required", []):
            if key not in value:
                return f"{at}.{key}: zorunlu"
        props = schema.get("properties", {})
        for key, sub in props.items():
            if key in value and (err := check(sub, value[key], f"{at}.{key}")):
                return err
        if schema.get("additionalProperties") is False and (extra := set(value) - set(props)):
            return f"{at}: fazla alan {sorted(extra)[0]}"
    if isinstance(value, list):
        if len(value) < schema.get("minItems", 0) or len(value) > schema.get("maxItems", len(value)):
            return f"{at}: öğe sayısı sınır dışı"
        if isinstance(sub := schema.get("items"), dict):
            for i, item in enumerate(value):
                if err := check(sub, item, f"{at}[{i}]"):
                    return err
    if isinstance(value, str) and len(value) > schema.get("maxLength", len(value)):
        return f"{at}: çok uzun"
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if value < schema.get("minimum", value) or value > schema.get("maximum", value):
            return f"{at}: aralık dışı"
    return None

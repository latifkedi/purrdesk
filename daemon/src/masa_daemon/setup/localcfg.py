"""Yerel yapılandırma: `masa.local.toml` içindeki tablo değerlerini (`[paths]`, `[panels.hava]`) güvenle yazar.

Gömülü yol yok: kullanıcı seçer. Dosya bozuksa ya da sonuç beklenen yapıyı vermezse hiçbir şey yazılmaz.
"""

import math
import os
import re
import tempfile
import tomllib
from pathlib import Path

from ..accounts import _locked
from ..vault.gate import CLOSED_DIRS, fold_part, long_path

_TABLE = re.compile(r"^\s*\[([^\[\]]+)\]\s*(#.*)?$")
_ARRAY = re.compile(r"^\s*\[\[([^\[\]]+)\]\]\s*(#.*)?$")  # [[accounts]] da geçerli tabloyu değiştirir

Scalar = str | int | float | bool


class LocalConfigError(ValueError):
    """Kullanıcıya gösterilebilir kısa Türkçe ileti taşır."""


def _quote(value: str) -> str:
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _dir_arg(value: object, what: str) -> Path:
    if not isinstance(value, str) or not value.strip() or any(ord(c) < 32 for c in value):
        raise LocalConfigError(f"{what} yolu boş ya da geçersiz")
    raw = os.path.expandvars(value.strip().strip('"'))
    if raw.startswith(("\\\\", "//")):
        raise LocalConfigError(f"{what} için ağ yolu desteklenmiyor (sunucu/paylaşım); yerel sürücüden bir klasör seç")
    path = Path(raw)
    if not path.is_absolute():
        raise LocalConfigError(f"{what} yolu tam yol olmalı (örn. D:/Notlarim/Vault)")
    if not path.is_dir():
        raise LocalConfigError(f"{what} klasörü bulunamadı: {path}")
    real = path.resolve()
    if real.parent == real:  # sürücü kökü (C:\): tüm diski vault/kod saymak yanlış ve tarama çok ağır olur
        raise LocalConfigError(f"{what} yolu sürücü kökü olamaz ({real}); içinde bir klasör seç")
    for cand in (path, real, long_path(real)):  # yazılan yol, bağlantı çözülmüş gerçek yol, 8.3 uzun ad
        if any(fold_part(part) in CLOSED_DIRS for part in cand.parts[1:]):
            raise LocalConfigError(f"{what} yolu özel/kapalı bir klasörü (ozel, .depolar) gösteremez")
    return real


def _read_old(target: Path) -> str:
    if not target.exists():
        return ""
    data = target.read_bytes()
    if data[:3] == bytes([0xEF, 0xBB, 0xBF]):
        raise LocalConfigError("masa.local.toml BOM'lu (UTF-8 BOM) kaydedilmiş; Not Defteri'nde BOM'suz UTF-8 olarak kaydet")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        raise LocalConfigError("masa.local.toml UTF-8 değil; BOM'suz UTF-8 olarak kaydet") from None


def write_paths(root: Path, vault_root: object, code_root: object = None) -> Path:
    """`root/masa.local.toml` içindeki [paths] değerlerini günceller; dosya yoksa oluşturur. Yazılan dosya yolunu döner."""
    vault = _dir_arg(vault_root, "Vault")
    code = _dir_arg(code_root, "Kod") if code_root not in (None, "") else None
    values: dict[str, Scalar] = {"vault_root": vault.as_posix()}
    if code:
        values["code_root"] = code.as_posix()  # verilmediyse eski code_root korunur
    return write_table(root, "paths", values, prepend=True)


def _toml_value(v: Scalar) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        if not math.isfinite(v):
            raise LocalConfigError("sayı sonlu olmalı")
        return repr(v)
    if any(ord(c) < 32 or ord(c) == 127 for c in v):
        raise LocalConfigError("değer denetim karakteri içeremez")
    return _quote(v)


def _split_lines(text: str) -> list[str]:
    """Yalnız LF'de böler (str.splitlines U+2028/U+0085 gibi TOML'da satır sonu olmayanlarda da böler)."""
    return [ln.removesuffix("\r") for ln in text.split("\n")] if text else []


def _deep_set(data: dict, path: list[str], values: dict[str, Scalar]) -> dict:
    """`data` kopyası; `path` tablosuna `values` birleştirilmiş. Yol üstünde tablo olmayan değer → biçim hatası."""
    out = dict(data)
    node = out
    for part in path:
        child = node.get(part, {})
        if not isinstance(child, dict):
            raise LocalConfigError("masa.local.toml biçimi beklenenden farklı; elle düzenle")
        node[part] = dict(child)
        node = node[part]
    node.update(values)
    return out


def write_table(root: Path, table: str, values: dict[str, Scalar], *, prepend: bool = False) -> Path:
    """`masa.local.toml` içinde `[table]` altındaki yalnız verilen anahtarları yazar (tablodaki öbür anahtarlar ve dosyanın
    geri kalanı korunur). Tablo yoksa eklenir (prepend: dosya başına, yoksa sona). Süreçler arası kilit + atomik
    değiştirme; sonuç beklenen TOML yapısını vermezse (ör. tablo satır içi tanımlı) hiçbir şey yazılmaz."""
    try:
        with _locked(root):  # hesap yönetimiyle aynı süreçler arası kilit
            return _write_locked(root, table, values, prepend)
    except LocalConfigError:
        raise
    except PermissionError:
        raise LocalConfigError("masa.local.toml salt okunur ya da başka bir program tarafından kullanılıyor; özelliğini kontrol et") from None
    except OSError as e:
        if "başka bir süreç" in str(e):
            raise LocalConfigError(str(e)) from None
        raise


def _write_locked(root: Path, table: str, values: dict[str, Scalar], prepend: bool) -> Path:
    target = root / "masa.local.toml"
    old = _read_old(target)
    try:
        before = tomllib.loads(old)
    except tomllib.TOMLDecodeError as e:
        raise LocalConfigError(f"masa.local.toml bozuk, elle düzelt ({e})") from None
    new_keys = [f"{k} = {_toml_value(v)}" for k, v in values.items()]
    key_re = re.compile(r"^\s*(" + "|".join(re.escape(k) for k in values) + r")\s*=")
    kept: list[str] = []
    current = ""
    for line in _split_lines(old):
        m, arr = _TABLE.match(line), _ARRAY.match(line)
        if m or arr:
            current = m.group(1).strip() if m else "[[" + arr.group(1).strip()
        elif current == table and key_re.match(line):
            continue  # eski değer: yenisi tablo başlığının hemen altına yazılır
        kept.append(line)
    while kept and not kept[-1].strip():
        kept.pop()
    out: list[str] = []
    done = False
    for line in kept:
        out.append(line)
        m = _TABLE.match(line)
        if m and m.group(1).strip() == table and not done:
            out.extend(new_keys)
            done = True
    if not done:
        block = [f"[{table}]", *new_keys]
        out = (block + [""] + out if out else block) if prepend else (out + [""] + block if out else block)
    text = "\n".join(out) + "\n"
    expect = _deep_set(before, table.split("."), values)
    try:
        if tomllib.loads(text) != expect:
            raise LocalConfigError("masa.local.toml biçimi beklenenden farklı; elle düzenle")
    except tomllib.TOMLDecodeError:
        raise LocalConfigError("masa.local.toml biçimi beklenenden farklı; elle düzenle") from None
    fd, tmp_name = tempfile.mkstemp(prefix="masa.local.", suffix=".tmp", dir=root)
    try:
        crlf = "\r\n" in old  # Not Defteri'yle CRLF kaydedilmiş dosya CRLF kalır (satır sonu karışmaz)
        with os.fdopen(fd, "w", encoding="utf-8", newline="\r\n" if crlf else "\n") as f:
            f.write(text)
        os.replace(tmp_name, target)
    finally:
        try:
            os.unlink(tmp_name)  # başarıda yok; hatada artık kalmasın
        except OSError:
            pass
    return target

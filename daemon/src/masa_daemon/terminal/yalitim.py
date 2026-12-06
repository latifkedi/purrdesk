"""Ajan yalıtımı (madde 19): Masa'nın açtığı terminallere daemon ortamından sır sızmasın.

Miras ortamdan (os.environ) adı ya da değeri sır gibi görünen değişkenler çıkarılır. Ajan kimlikleri araç başına
geçer (karar 26.11 23:00): ANTHROPIC_* + CLAUDE_CODE_OAUTH_TOKEN yalnız claude, OPENAI_* + CODEX_API_KEY yalnız codex,
GEMINI_* + GOOGLE_* yalnız agy/gemini terminaline; düz kabuk terminaline (arac=None) hiçbiri geçmez. Profil/hesap `env`'i ayıklamadan SONRA uygulanır:
kullanıcının bilerek verdiği değişken geçer (bilinçli kaçış yolu). `MASA_YALITIM_ENV=0` ayıklamayı kapatır.
Değer loglanmaz; yalnız ad listesi döner.
"""

from __future__ import annotations

import os
import re
from collections.abc import MutableMapping
from pathlib import Path

AJAN_KIMLIK = frozenset({
    "CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "OPENAI_API_KEY", "CODEX_API_KEY",
    "GEMINI_API_KEY", "GOOGLE_API_KEY",
})
# Değişken öneki/adı -> o değişkeni alabilen ajan araçları. Burada eşleşen değişken başka araca ve düz kabuğa geçmez.
_GOOGLE_ARAC = frozenset({"agy", "gemini"})
_ARAC_ONEK: tuple[tuple[str, frozenset[str]], ...] = (
    ("ANTHROPIC_", frozenset({"claude"})),
    ("OPENAI_", frozenset({"codex"})),
    ("GEMINI_", _GOOGLE_ARAC),
    ("GOOGLE_", _GOOGLE_ARAC),
)
_ARAC_AD = {"CLAUDE_CODE_OAUTH_TOKEN": frozenset({"claude"}), "CODEX_API_KEY": frozenset({"codex"})}
AJAN_ARACLARI = frozenset({"claude", "codex", "agy", "gemini"})


def arac_sahibi(ad: str) -> frozenset[str] | None:
    """Değişken bir ajan aracına aitse o araç kümesi, değilse None."""
    buyuk = ad.upper()
    if buyuk in _ARAC_AD:
        return _ARAC_AD[buyuk]
    for onek, araclar in _ARAC_ONEK:
        if buyuk.startswith(onek):
            return araclar
    return None
_AD = re.compile(
    r"(?:TOKEN|SECRET|PASSWORD|PASSWD|PASSPHRASE|API_?KEY|ACCESS_?KEY|SECRET_?KEY|PRIVATE_?KEY|CREDENTIALS?|_PAT"
    r"|_PWD|CLIENT_SECRET|CONNECTION_?STRING|SAS_KEY|SIGNING_KEY|_KEY|_AUTH)$|SECRET|PASSWORD|COOKIE",
    re.IGNORECASE,
)
_DEGER = re.compile(
    r"\bsk-(?:ant-|proj-)?[A-Za-z0-9_-]{20,}|\bgh[pousr]_[A-Za-z0-9]{30,}|\bgithub_pat_[A-Za-z0-9_]{30,}"
    r"|\bAIza[A-Za-z0-9_-]{30,}|\bxox[baprs]-[A-Za-z0-9-]{10,}|\b(?:AKIA|ASIA)[A-Z0-9]{16}\b"
    r"|-----BEGIN [A-Z ]*PRIVATE KEY-----|://[^/\s:@]+:[^/\s@]+@"
    r"|\bhf_[A-Za-z0-9]{30,}|\bglpat-[A-Za-z0-9_-]{20,}|\bgsk_[A-Za-z0-9]{20,}|\bxai-[A-Za-z0-9]{20,}"
    r"|\bya29\.[A-Za-z0-9_-]{20,}"
    r"|\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\."
)
_KORU = frozenset({"PATH", "PATHEXT", "PWD", "OLDPWD"})


def sir_mi(ad: str, deger: str, arac: str | None = None) -> bool:
    """`arac`: terminalin ajan aracı (claude|codex|agy|gemini) ya da düz kabuk için None."""
    buyuk = ad.upper()
    sahip = arac_sahibi(buyuk)
    if sahip is not None:  # ajan değişkeni: yalnız kendi aracına geçer (değer denetimi yok: anahtarın kendisi)
        return arac not in sahip
    if buyuk in _KORU:
        return False
    if buyuk.startswith("MASA_") and buyuk != "MASA_TOKEN":  # Masa'nın kendi değişkenleri: yalnız DEĞER denetlenir
        return bool(_DEGER.search(deger or ""))
    return bool(_AD.search(ad) or _DEGER.search(deger or ""))


def sirlari_ayikla(env: MutableMapping[str, str], arac: str | None = None) -> list[str]:
    """Yerinde siler; silinen ADLARI döner (değer değil). `arac` None: düz kabuk (ajan anahtarı geçmez)."""
    if env.get("MASA_YALITIM_ENV") == "0":
        return []
    arac = arac if arac in AJAN_ARACLARI else None
    silinen = sorted(k for k, v in env.items() if sir_mi(k, v, arac))
    for k in silinen:
        del env[k]
    return silinen


_KENDI_SRC = Path(__file__).resolve().parents[2]  # masa_daemon'un içe aktarıldığı daemon/src


def daemon_python_izini_ayikla(env: MutableMapping[str, str]) -> None:
    """Daemon'un kendi daemon/src'si çocuk süreçlere (kullanıcı terminali, bileşen) PYTHONPATH ile geçmez: eski kabuk
    sürümleri ya da elle başlatma bunu ortama koymuş olabilir. Kullanıcının kendi PYTHONPATH girdileri ve diğer PYTHON*
    değerleri korunur (terminal kullanıcının ortamıdır)."""
    ad = next((k for k in env if k.upper() == "PYTHONPATH"), None)
    if ad is None:
        return
    kendi = os.path.normcase(str(_KENDI_SRC))
    kalan = [p for p in env[ad].split(os.pathsep) if p and os.path.normcase(os.path.abspath(p)) != kendi]
    if kalan:
        env[ad] = os.pathsep.join(kalan)
    else:
        del env[ad]

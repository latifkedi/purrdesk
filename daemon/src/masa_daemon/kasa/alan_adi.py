"""W2-H denetim 1 O1: kayıt edilebilir alan adı (eTLD+1) yaklaşığı, ek bağımlılık olmadan.

`kasa.lookup` yalnız sorgunun kayıt edilebilir alan adı kaydınkiyle AYNIYSA eşleşir; genel sonek (com, com.tr,
co.uk…) sorgusu reddedilir. Tam Public Suffix List yerine: bilinen çok etiketli sonekler + "2 harfli ülke kodu
altında genel ikinci düzey ad (co, com, gov…)" kuralı. DİKKAT: listede olmayan bir paylaşımlı barındırma soneki
kiracıları AYNI siteymiş gibi eşler (`a.barindirma.app`, `b.barindirma.app`); yeni sağlayıcı buraya eklenmeli.
"""

from __future__ import annotations

import ipaddress
import re

# Ülke kodu altında ikinci düzey olarak sık kullanılan genel adlar (com.tr, co.uk, gov.br, ac.jp …)
_GENERIC_SLD = frozenset({
    "ac", "av", "bel", "biz", "co", "com", "ed", "edu", "gen", "go", "gob", "gov", "gv", "id", "info", "k12",
    "ltd", "me", "mil", "ne", "net", "nhs", "nic", "nom", "or", "org", "plc", "pol", "sch", "tv", "web",
    # denetim 2: .tr altındaki diğer genel ikinci düzey adlar (name.tr, tel.tr, dr.tr, bbs.tr, kep.tr, tsk.tr)
    "name", "tel", "dr", "bbs", "kep", "tsk", "mobi",
})
# ccTLD kuralına uymayan, sık görülen çok etiketli sonekler
_EXTRA_SUFFIXES = frozenset({
    "github.io", "gitlab.io", "pages.dev", "workers.dev", "vercel.app", "netlify.app", "herokuapp.com",
    "blogspot.com", "blogspot.co.uk", "azurewebsites.net", "cloudfront.net", "appspot.com", "firebaseapp.com", "web.app",
    "s3.amazonaws.com", "onrender.com", "fly.dev", "ngrok.io", "ngrok-free.app", "r2.dev",
    "ngrok-free.dev", "ngrok.app", "ngrok.dev", "trycloudflare.com", "blob.core.windows.net",
    "uk.com", "gb.com", "eu.com", "us.com", "de.com", "co.com",
})
# Bölge ya da ülke adı taşıyan paylaşımlı barındırma: soldaki etiket her kiracıda başkadır (Public Suffix List)
_KIRACI_SONEKI = re.compile(
    r"blogspot\.(?:com?\.)?[a-z]{2}"
    r"|s3(?:-website)?(?:\.dualstack)?[.-][a-z]{2}(?:-[a-z]+)+-\d\.amazonaws\.com"
    r"|[a-z0-9-]+\.run\.app"
    r"|z\d+\.web\.core\.windows\.net")


def _is_ip(host: str) -> bool:
    try:
        ipaddress.ip_address(host.strip("[]"))
        return True
    except ValueError:
        return False


def is_public_suffix(host: str) -> bool:
    labels = host.split(".")
    if len(labels) == 1:
        return not _is_ip(host) and host != "localhost"
    if host in _EXTRA_SUFFIXES or _KIRACI_SONEKI.fullmatch(host):
        return True
    return len(labels) == 2 and len(labels[1]) == 2 and labels[0] in _GENERIC_SLD


def registrable(host: str) -> str | None:
    """Normalize edilmiş host'un kayıt edilebilir alanı; host'un kendisi genel sonekse None.
    IP adresi ve tek etiketli yerel adlar (localhost) kendisidir."""
    host = host.strip(".").lower()
    if not host:
        return None
    if _is_ip(host) or host == "localhost":
        return host
    if is_public_suffix(host):
        return None
    labels = host.split(".")
    for i in range(1, len(labels)):  # en uzun genel sonek önce (s3.amazonaws.com, com.tr, com)
        if is_public_suffix(".".join(labels[i:])):
            return ".".join(labels[i - 1:])
    return host

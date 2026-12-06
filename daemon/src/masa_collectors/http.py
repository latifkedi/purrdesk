"""Ortak HTTP yardımcısı: zaman aşımı, artan beklemeyle yeniden deneme, TLS doğrulaması açık, tarayıcı kimliği,
boyut üst sınırı, yönlendirme sınırı, SSRF süzgeci (loopback/özel/link-local hedef ve yönlendirme reddi). Yalnız http/https."""

import http.client
import ipaddress
import json
import socket
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from typing import Any

USER_AGENT = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36")
MAX_BYTES = 5_000_000
DNS_TIMEOUT_S = 5.0  # getaddrinfo engelleyici; Http(timeout) DNS'i kapsamaz


class HttpError(Exception):
    pass


def blocked_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """Genel internet olmayan adres mi (loopback, özel ağ, link-local/bulut meta verisi, ayrılmış, çoklu yayın, belirsiz)?"""
    mapped = getattr(ip, "ipv4_mapped", None)
    if mapped is not None:  # ::ffff:127.0.0.1 gibi sarmalanmış IPv4
        return blocked_ip(mapped)
    return (ip.is_loopback or ip.is_link_local or ip.is_private or ip.is_reserved or ip.is_multicast
            or ip.is_unspecified or not ip.is_global)


def resolve_host(host: str) -> list[str]:
    """Ad → tüm IP adresleri (testlerde taklit edilir). Çözülemezse socket.gaierror, DNS_TIMEOUT_S içinde bitmezse
    TimeoutError (ikisi de OSError) fırlar; çözümleme ayrı arka plan iş parçacığında koşar."""
    box: dict[str, Any] = {}

    def work() -> None:
        try:
            box["ips"] = sorted({str(info[4][0]) for info in socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)})
        except BaseException as e:  # noqa: BLE001 - istisna çağırana aktarılır
            box["err"] = e

    t = threading.Thread(target=work, name="masa-dns", daemon=True)
    t.start()
    t.join(DNS_TIMEOUT_S)
    if t.is_alive():
        raise TimeoutError(f"DNS çözümlemesi zaman aşımına uğradı: {host}")
    if "err" in box:
        raise box["err"]
    return box["ips"]


def check_url(url: str, resolver: Callable[[str], list[str]] | None = None) -> None:
    """İstek/yönlendirme hedefi genel internette değilse HttpError. IP literal doğrudan, ad DNS çözümlemesiyle denetlenir;
    çözülen adreslerden biri bile yerel/özelse reddedilir. Not: çözümleme ile bağlantı arasında DNS yeniden eşleme
    (rebinding) penceresi vardır (IP sabitleme açık soru: SNI/Host korunarak bağlanmak urllib altında ayrı bir
    bağlantı sınıfı ister); bu süzgeç saldırı yüzeyini daraltır, ağ düzeyi yalıtımın yerine geçmez."""
    parts = urllib.parse.urlsplit(url)
    if parts.scheme.lower() not in ("http", "https"):
        raise HttpError("yalnız http/https")
    host = parts.hostname
    if not host:
        raise HttpError("adres ana makine adı içermiyor")
    try:
        ips = [ipaddress.ip_address(host.split("%", 1)[0])]
    except ValueError:
        ips = [ipaddress.ip_address(a.split("%", 1)[0]) for a in (resolver or resolve_host)(host)]
    for ip in ips:
        if blocked_ip(ip):
            raise HttpError("özel/yerel ağ adresi reddedildi (SSRF koruması)")


class _Redirects(urllib.request.HTTPRedirectHandler):
    max_redirections = 5  # zincir sınırı
    max_repeats = 1  # aynı adrese ikinci dönüş = döngü

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[no-untyped-def]
        target = urllib.parse.urljoin(req.full_url, newurl)  # stdlib zaten birleştirir; doğrudan çağrıda da güvenli
        check_url(target)  # yönlendirme hedefi de aynı süzgeçten geçer
        return super().redirect_request(req, fp, code, msg, headers, target)


def _reject_constant(val: str) -> Any:
    raise ValueError(f"geçersiz JSON sabiti: {val}")


def build_opener() -> urllib.request.OpenerDirector:
    ctx = ssl.create_default_context()  # CERT_REQUIRED + check_hostname; kapatılmaz (AGENTS yasakları)
    return urllib.request.build_opener(urllib.request.HTTPSHandler(context=ctx), _Redirects())


class Http:
    def __init__(self, timeout: float = 10.0, retries: int = 2, backoff: float = 0.5, max_bytes: int = MAX_BYTES,
                 sleep: Callable[[float], None] = time.sleep) -> None:
        self.timeout, self.retries, self.backoff, self.max_bytes, self.sleep = timeout, retries, backoff, max_bytes, sleep
        self.opener = build_opener()

    def _once(self, url: str, headers: dict[str, str], timeout: float) -> bytes:
        check_url(url)
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "*/*", **headers})
        with self.opener.open(req, timeout=timeout) as resp:
            length = resp.headers.get("Content-Length")
            if length and length.isdigit() and int(length) > self.max_bytes:
                raise HttpError(f"yanıt çok büyük ({length} bayt)")
            body = resp.read(self.max_bytes + 1)
        if len(body) > self.max_bytes:
            raise HttpError(f"yanıt çok büyük (>{self.max_bytes} bayt)")
        return body

    def get(self, url: str, headers: dict[str, str] | None = None, timeout: float | None = None) -> bytes:
        if not url.lower().startswith(("https://", "http://")):
            raise HttpError("yalnız http/https")
        last = "bilinmeyen hata"
        for attempt in range(self.retries + 1):
            if attempt:
                self.sleep(self.backoff * 2 ** (attempt - 1))
            try:
                return self._once(url, headers or {}, timeout or self.timeout)
            except urllib.error.HTTPError as e:  # URLError'dan önce: HTTPError onun alt sınıfı
                last = f"HTTP {e.code}"
                if e.code < 500 and e.code != 429:  # 4xx, yönlendirme döngüsü: tekrar denemek boşuna
                    break
            except (urllib.error.URLError, TimeoutError, http.client.HTTPException, OSError) as e:
                last = type(e).__name__ + (f": {e.reason}" if isinstance(e, urllib.error.URLError) else "")
                if isinstance(getattr(e, "reason", None), ssl.SSLError):
                    break  # sertifika hatası düzelmez
        raise HttpError(f"{last} ({url[:120]})")

    def get_json(self, url: str, headers: dict[str, str] | None = None, timeout: float | None = None) -> Any:
        raw = self.get(url, {"Accept": "application/json", **(headers or {})}, timeout)
        try:
            return json.loads(raw.decode("utf-8"), parse_constant=_reject_constant)
        except (UnicodeDecodeError, ValueError) as e:
            raise HttpError(f"geçersiz JSON: {type(e).__name__}") from None

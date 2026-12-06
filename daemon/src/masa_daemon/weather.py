"""24.11 paket D: hava paneli konum seçimi.

`weather.search`: önce yerleşik Türkiye il merkezleri (ağsız çalışır, Türkçe harf duyarsız: "izmir" = "İZMİR" = "Izmir"),
sonra Open-Meteo geocoding (anahtarsız, TLS doğrulamalı ortak HTTP istemcisi). Ağ yoksa yalnız yerel liste + not.
`weather.set`: seçimi `masa.local.toml [panels.hava]`a kilitli + atomik yazar (localcfg.write_table) ve toplayıcıyı
hava paneli hemen koşacak biçimde yeniden başlatır. Sorgu metni loglanmaz.
"""

import asyncio
import logging
import math
import threading
import time
import unicodedata
import urllib.parse
from collections import OrderedDict
from typing import Any

from masa_collectors.http import Http, HttpError

from . import protocol as p
from .setup import localcfg
from .ws_control import ControlError

LOG = logging.getLogger("masa.weather")
GEOCODE_URL = "https://geocoding-api.open-meteo.com/v1/search"
MAX_RESULTS = 12
CACHE_SIZE = 32
CACHE_TTL_S = 600.0

# İl merkezleri: Open-Meteo geocoding (feature_code PPLA/PPLC), 24.11.2026'da çekildi; 2 ondalık (~1 km) yeter.
TR_ILLER: tuple[tuple[str, float, float], ...] = (
    ("Adana", 36.99, 35.33), ("Adıyaman", 37.76, 38.28), ("Afyonkarahisar", 38.76, 30.54), ("Ağrı", 39.71, 43.04),
    ("Amasya", 40.65, 35.83), ("Ankara", 39.92, 32.85), ("Antalya", 36.91, 30.7), ("Artvin", 41.18, 41.82),
    ("Aydın", 37.85, 27.84), ("Balıkesir", 39.65, 27.89), ("Bilecik", 40.14, 29.98), ("Bingöl", 38.88, 40.49),
    ("Bitlis", 38.4, 42.11), ("Bolu", 40.74, 31.61), ("Burdur", 37.72, 30.29), ("Bursa", 40.2, 29.06),
    ("Çanakkale", 40.16, 26.41), ("Çankırı", 40.6, 33.62), ("Çorum", 40.55, 34.95), ("Denizli", 37.77, 29.09),
    ("Diyarbakır", 37.91, 40.22), ("Edirne", 41.68, 26.56), ("Elazığ", 38.67, 39.22), ("Erzincan", 39.74, 39.49),
    ("Erzurum", 39.91, 41.28), ("Eskişehir", 39.78, 30.52), ("Gaziantep", 37.06, 37.38), ("Giresun", 40.92, 38.39),
    ("Gümüşhane", 40.46, 39.47), ("Hakkari", 37.57, 43.74), ("Hatay", 36.21, 36.16), ("Isparta", 37.76, 30.55),
    ("Mersin", 36.81, 34.64), ("İstanbul", 41.01, 28.95), ("İzmir", 38.41, 27.14), ("Kars", 40.6, 43.09),
    ("Kastamonu", 41.38, 33.78), ("Kayseri", 38.73, 35.49), ("Kırklareli", 41.74, 27.23), ("Kırşehir", 39.15, 34.16),
    ("Kocaeli", 40.76, 29.93), ("Konya", 37.87, 32.48), ("Kütahya", 39.42, 29.98), ("Malatya", 38.35, 38.32),
    ("Manisa", 38.61, 27.43), ("Kahramanmaraş", 37.58, 36.93), ("Mardin", 37.31, 40.74), ("Muğla", 37.22, 28.37),
    ("Muş", 38.73, 41.48), ("Nevşehir", 38.62, 34.71), ("Niğde", 37.97, 34.68), ("Ordu", 40.98, 37.89),
    ("Rize", 41.02, 40.52), ("Sakarya", 40.78, 30.4), ("Samsun", 41.28, 36.34), ("Siirt", 37.93, 41.94),
    ("Sinop", 42.03, 35.16), ("Sivas", 39.75, 37.02), ("Tekirdağ", 40.98, 27.51), ("Tokat", 40.31, 36.55),
    ("Trabzon", 41.01, 39.73), ("Tunceli", 39.1, 39.54), ("Şanlıurfa", 37.17, 38.79), ("Uşak", 38.67, 29.41),
    ("Van", 38.49, 43.38), ("Yozgat", 39.82, 34.8), ("Zonguldak", 41.45, 31.79), ("Aksaray", 38.37, 34.03),
    ("Bayburt", 40.26, 40.22), ("Karaman", 37.18, 33.22), ("Kırıkkale", 39.85, 33.51), ("Batman", 37.89, 41.13),
    ("Şırnak", 37.51, 42.45), ("Bartın", 41.64, 32.34), ("Ardahan", 41.11, 42.7), ("Iğdır", 39.92, 44.05),
    ("Yalova", 40.66, 29.28), ("Karabük", 41.2, 32.63), ("Kilis", 36.72, 37.12), ("Osmaniye", 37.07, 36.25),
    ("Düzce", 40.84, 31.16),
)

_ASCII = str.maketrans({"ı": "i", "ş": "s", "ğ": "g", "ü": "u", "ö": "o", "ç": "c", "â": "a", "î": "i", "û": "u"})


def clean_text(value: str, cap: int) -> str:
    """Denetim/biçim karakterleri düşer, boşluk sadeleşir, uzunluk sınırlanır."""
    kept = "".join(c for c in value if unicodedata.category(c)[0] != "C")
    return " ".join(kept.split())[:cap]


def fold(value: str) -> str:
    """Türkçe duyarlı, harf ve şapka duyarsız karşılaştırma anahtarı: İ→i, I→ı, sonra ASCII'ye (ı→i, ş→s …)."""
    low = unicodedata.normalize("NFC", value).replace("İ", "i").replace("I", "ı").lower()  # NFC: I+U+0307 → İ
    return " ".join(low.translate(_ASCII).split())


def _tr(name: str, lat: float, lon: float) -> p.WeatherPlace:
    return p.WeatherPlace(name=name, admin1=name, country="Türkiye", country_code="TR", latitude=lat, longitude=lon)


def local_matches(query: str) -> list[p.WeatherPlace]:
    """Yerleşik il listesinde önce önek, sonra içeren eşleşmeler."""
    q = fold(query)
    if not q:
        return []
    pre = [_tr(*row) for row in TR_ILLER if fold(row[0]).startswith(q)]
    mid = [_tr(*row) for row in TR_ILLER if q in fold(row[0]) and not fold(row[0]).startswith(q)]
    return pre + mid


def _coord(v: Any, lim: float) -> float | None:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or abs(v) > lim:
        return None
    return round(float(v), 4)


def _opt(v: Any, cap: int) -> str | None:
    return (clean_text(v, cap) or None) if isinstance(v, str) else None


def parse_geocode(raw: Any) -> list[p.WeatherPlace]:
    """Open-Meteo yanıtı → yerler. Şekli tutmayan kayıt atlanır (uydurma yok); `results` yoksa boş liste."""
    rows = raw.get("results") if isinstance(raw, dict) else None
    out: list[p.WeatherPlace] = []
    for r in rows if isinstance(rows, list) else []:
        if not isinstance(r, dict):
            continue
        name = _opt(r.get("name"), 60)
        lat, lon = _coord(r.get("latitude"), 90), _coord(r.get("longitude"), 180)
        if not name or lat is None or lon is None:
            continue
        cc = r.get("country_code")
        out.append(p.WeatherPlace(
            name=name, admin1=_opt(r.get("admin1"), 60), country=_opt(r.get("country"), 60),
            country_code=cc.upper() if isinstance(cc, str) and len(cc) == 2 and cc.isalpha() else None,
            latitude=lat, longitude=lon))
    return out


def _same(a: p.WeatherPlace, b: p.WeatherPlace) -> bool:
    return fold(a.name) == fold(b.name) and abs(a.latitude - b.latitude) < 0.15 and abs(a.longitude - b.longitude) < 0.15


def merge(local: list[p.WeatherPlace], remote: list[p.WeatherPlace]) -> list[p.WeatherPlace]:
    """Yerel il listesi önce; uzaktan gelenlerden aynı yer düşer, Türkiye sonuçları öne alınır."""
    extra = [r for r in remote if not any(_same(r, x) for x in local)]
    extra.sort(key=lambda r: r.country_code != "TR")  # kararlı sıralama: API'nin önem sırası korunur
    return (local + extra)[:MAX_RESULTS]


class WeatherService:
    def __init__(self, cfg: Any, panels: Any = None, http: Http | None = None,
                 clock: Any = time.monotonic) -> None:
        self.cfg, self.panels, self.clock = cfg, panels, clock
        self.http = http or Http(timeout=5.0, retries=1, max_bytes=256_000)
        self._cache: OrderedDict[str, tuple[float, list[p.WeatherPlace]]] = OrderedDict()
        self._write_lock = asyncio.Lock()
        self._cache_lock = threading.Lock()  # _geocode to_thread ile eşzamanlı koşar: OrderedDict tek başına güvenli değil

    def _geocode(self, query: str) -> list[p.WeatherPlace]:
        key = fold(query)
        with self._cache_lock:
            hit = self._cache.get(key)
        if hit and self.clock() - hit[0] < CACHE_TTL_S:
            return hit[1]
        url = GEOCODE_URL + "?" + urllib.parse.urlencode(
            {"name": query, "count": 10, "language": "tr", "format": "json"})
        places = parse_geocode(self.http.get_json(url))
        with self._cache_lock:
            self._cache[key] = (self.clock(), places)
            self._cache.move_to_end(key)
            while len(self._cache) > CACHE_SIZE:
                self._cache.popitem(last=False)
        return places

    async def search(self, params: p.WeatherSearchParams) -> p.WeatherSearchResult:
        query = clean_text(params.query, 80)
        if not fold(query):
            return p.WeatherSearchResult(places=[], online=False)
        local = local_matches(query)
        if len(fold(query)) < 2:
            return p.WeatherSearchResult(places=local[:MAX_RESULTS], online=False)
        try:
            remote = await asyncio.to_thread(self._geocode, query)
        except Exception as e:  # noqa: BLE001 - beklenmeyen istisna da yerel listeyle sonuçlanır, hub'a çıkmaz
            known = isinstance(e, (HttpError, OSError, ValueError))
            (LOG.info if known else LOG.warning)("konum araması çevrim içi yapılamadı: %s", type(e).__name__)  # sorgu loglanmaz
            note = "Çevrim içi arama yapılamadı (ağ yok ya da servis yanıt vermedi); yalnız Türkiye illeri listelendi"
            return p.WeatherSearchResult(places=local[:MAX_RESULTS], online=False, note=note)
        return p.WeatherSearchResult(places=merge(local, remote), online=True)

    async def set(self, place: p.WeatherPlace) -> p.WeatherPlace:
        name = clean_text(place.name, 60)
        if not name:
            raise ControlError("bad_request", "Şehir adı boş olamaz")
        clean = place.model_copy(update={"name": name})
        values: dict[str, localcfg.Scalar] = {
            "location": name, "latitude": round(clean.latitude, 4), "longitude": round(clean.longitude, 4)}
        try:
            async with self._write_lock:
                await asyncio.to_thread(localcfg.write_table, self.cfg.root, "panels.hava", values)
        except localcfg.LocalConfigError as e:
            raise ControlError("bad_request", str(e)) from None
        except OSError:
            raise ControlError("internal", "masa.local.toml yazılamadı") from None
        if self.panels is not None:
            await asyncio.to_thread(self.panels.restart, {"hava"})  # kill_tree bloklar: iş parçacığında; PanelService kilitli
        return clean


def setup_weather(app: Any) -> WeatherService:
    st = app.state
    svc = WeatherService(st.config, getattr(st, "panels", None))
    st.weather = svc
    st.hub.register("weather.search", svc.search)
    st.hub.register("weather.set", svc.set)
    return svc

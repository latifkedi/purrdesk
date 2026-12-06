"""Hava toplayıcısı: Open-Meteo (anahtarsız). Konum ayardan gelir; koda kişisel konum yazılmaz."""

import math
import re
import urllib.parse

API = "https://api.open-meteo.com/v1/forecast"
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
DEFAULT = {"location": "Ankara", "latitude": 39.93, "longitude": 32.86}  # nötr varsayılan (başkent)


def _coord(v, lo, hi, name):
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or not lo <= v <= hi:
        raise ValueError(f"ayar geçersiz: {name} {lo:g} ile {hi:g} arasında sayı olmalı")
    return float(v)


def _num(v, lo, hi):
    """Sonlu sayı ve makul aralık; aksi halde None (uydurma değer yok)."""
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or not lo <= v <= hi:
        return None
    return float(v)


def _code(v):
    return v if isinstance(v, int) and not isinstance(v, bool) and 0 <= v <= 99 else None


def parse(raw, location):
    """Open-Meteo yanıtını şemaya çevirir. Beklenmeyen şekil → ValueError (kart bayatlar, son iyi veri kalır)."""
    if not isinstance(raw, dict):
        raise ValueError("Open-Meteo şeması değişti: kök nesne değil")
    cur, daily = raw.get("current"), raw.get("daily")
    if not isinstance(cur, dict) or not isinstance(daily, dict):
        raise ValueError("Open-Meteo şeması değişti: current/daily yok")
    temp, code = _num(cur.get("temperature_2m"), -100, 100), _code(cur.get("weather_code"))
    if temp is None or code is None:
        raise ValueError("Open-Meteo şeması değişti: anlık değerler okunamadı")
    cols = {k: daily.get(k) for k in ("time", "weather_code", "temperature_2m_max", "temperature_2m_min",
                                       "precipitation_probability_max")}
    if not all(isinstance(c, list) for c in cols.values()) or len({len(c) for c in cols.values()}) != 1:
        raise ValueError("Open-Meteo şeması değişti: günlük diziler tutarsız")
    days = []
    for d, c, hi, lo, pr in zip(*cols.values()):
        hi, lo, c = _num(hi, -100, 100), _num(lo, -100, 100), _code(c)
        if not isinstance(d, str) or not DATE_RE.match(d) or hi is None or lo is None or c is None:
            continue  # bozuk gün atlanır, uydurulmaz
        p = _num(pr, 0, 100)
        days.append({"date": d, "code": c, "tmax": hi, "tmin": lo, "precip": None if p is None else round(p)})
    if not days:
        raise ValueError("Open-Meteo şeması değişti: kullanılabilir gün yok")
    wind = _num(cur.get("wind_speed_10m"), 0, 500)
    tz = raw.get("timezone")
    return {"location": location, "timezone": tz[:64] if isinstance(tz, str) else "", "current": {"temp": temp, "code": code, "wind": wind},
            "days": days[:4]}


def collect(ctx):
    s = ctx.settings
    location = s.get("location", DEFAULT["location"])
    if not isinstance(location, str) or not location.strip():
        raise ValueError("ayar geçersiz: location boş olamaz")
    lat = _coord(s.get("latitude", DEFAULT["latitude"]), -90, 90, "latitude")
    lon = _coord(s.get("longitude", DEFAULT["longitude"]), -180, 180, "longitude")
    query = urllib.parse.urlencode({
        "latitude": f"{lat:.4f}", "longitude": f"{lon:.4f}", "timezone": "auto", "forecast_days": 4,
        "current": "temperature_2m,weather_code,wind_speed_10m",
        "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max",
    }, safe=",")
    data = parse(ctx.http.get_json(f"{API}?{query}"), " ".join(location.split())[:60])
    data["generated_at"] = ctx.now().isoformat()
    return data

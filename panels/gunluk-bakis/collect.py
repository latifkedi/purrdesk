"""Günlük Bakış toplayıcısı: tools/daily_brief.py kaynak zincirlerini ortak HTTP yardımcısıyla koşturur.

Çıktı şekli eski `data/daily-brief.json` ile aynıdır (protokoldeki DailyBrief); daemon iki dosyayı da okur.
"""

import datetime
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

import daily_brief as db  # noqa: E402

MARKET_KEYS = ("key", "label", "value", "change_pct", "as_of", "stale")
NEWS_KEYS = ("title", "source", "url", "published_at")


def collect(ctx):
    # Bu süreç tek koşuluktur: modül genelindeki http_get'i ortak yardımcıyla değiştirmek yalnız bu koşuyu etkiler.
    db.http_get = lambda url, timeout=db.DEFAULT_TIMEOUT: ctx.http.get(url, timeout=timeout)
    prev = ctx.previous if isinstance(ctx.previous, dict) else {}
    prev_markets = {m["key"]: m for m in prev.get("markets", [])
                    if isinstance(m, dict) and all(k in m for k in MARKET_KEYS)}
    prev_news = [n for n in prev.get("news", []) if isinstance(n, dict) and all(k in n for k in NEWS_KEYS)]
    s = ctx.settings
    ahbar = Path(str(s.get("ahbar_path") or "../haber/data/latest.tr.json"))
    if not ahbar.is_absolute():
        ahbar = (ROOT / ahbar).resolve()
    market_4 = str(s.get("market_4") or "EUR/TRY").upper()
    if market_4 not in ("EUR/TRY", "BTC/USD"):
        market_4 = "EUR/TRY"
    timeout = float(s.get("source_timeout_s", db.DEFAULT_TIMEOUT))
    now = ctx.now()
    now_iso = now.isoformat()
    markets = db.collect_markets(prev_markets, now_iso=now_iso, timeout=timeout, market_4=market_4)
    news = db.collect_news(str(ahbar), prev_news, now_iso=now_iso, timeout=timeout, max_items=3)
    if all(m.get("stale") for m in markets) and not any(n not in prev_news for n in news):
        raise RuntimeError("hiçbir kaynağa ulaşılamadı")  # son iyi veri dosyada kalır; kart yaşından bayatlar
    expires = now + datetime.timedelta(minutes=int(s.get("expires_minutes", 45)))
    return {"generated_at": now_iso, "expires_at": expires.isoformat(), "news": news, "markets": markets}

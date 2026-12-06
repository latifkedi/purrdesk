#!/usr/bin/env python3
"""tools/daily_brief.py - Masa Günlük Bakış veri toplayıcı.

Haberler (RSS birincil + yerel Ahbar yedeği) ve piyasalar (BIST 100, USD/TRY, Gram Altın, EUR/TRY veya BTC/USD)
verilerini toplayıp data/daily-brief.json dosyasına atomik olarak kaydeder.
Yalnız Python standart kütüphanesini (stdlib) kullanır.
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import pathlib
import sys
import tempfile
import tomllib
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from typing import Any, Callable, Dict, List, Optional, Tuple

ROOT = pathlib.Path(__file__).resolve().parent.parent

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/122.0.0.0 Safari/537.36"
)

DEFAULT_TIMEOUT = 5.0
_MARKET_KEYS = ("key", "label", "value", "change_pct", "as_of", "stale")
_DEFAULT_AHBAR_REL = "../haber/data/latest.tr.json"
_VALID_MARKET_4 = ("EUR/TRY", "BTC/USD")


def load_daily_brief_config(root: Optional[pathlib.Path] = None) -> Dict[str, str]:
    """masa.toml ve masa.local.toml [daily_brief] bölümünden yapılandırmayı okur."""
    base_root = root or ROOT
    cfg: Dict[str, Any] = {}
    for name in ("masa.toml", "masa.local.toml"):
        cfg_file = base_root / name
        if cfg_file.is_file():
            try:
                parsed = tomllib.loads(cfg_file.read_text(encoding="utf-8"))
                if isinstance(parsed.get("daily_brief"), dict):
                    cfg.update(parsed["daily_brief"])
            except (OSError, tomllib.TOMLDecodeError):
                pass
    raw_ahbar = cfg.get("ahbar_path")
    ahbar_str = raw_ahbar.strip() if isinstance(raw_ahbar, str) and raw_ahbar.strip() else _DEFAULT_AHBAR_REL
    ahbar_p = pathlib.Path(ahbar_str)
    if not ahbar_p.is_absolute():
        ahbar_p = (base_root / ahbar_p).resolve()
    raw_m4 = cfg.get("market_4")
    market_4 = raw_m4.strip().upper() if isinstance(raw_m4, str) and raw_m4.strip() else "EUR/TRY"
    if market_4 not in _VALID_MARKET_4:
        market_4 = "EUR/TRY"
    return {"ahbar_path": str(ahbar_p), "market_4": market_4}


def http_get(url: str, timeout: float = DEFAULT_TIMEOUT) -> bytes:
    """Belirtilen URL'den HTTP GET isteği ile veri çeker (5 sn zaman aşımı, özel User-Agent)."""
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/json, application/xml, text/xml, */*",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


# ----------------------------------------------------------------------
# Piyasa Veri Çekicileri (Markets)
# ----------------------------------------------------------------------


def parse_yahoo_chart(data_bytes: bytes) -> Tuple[float, float]:
    """Yahoo Finance v8 chart yanıtından (fiyat, değişim_yüzdesi) döner."""
    data = json.loads(data_bytes.decode("utf-8"))
    res = data.get("chart", {}).get("result", [])
    if not res:
        raise ValueError("Yahoo chart verisi boş veya hatalı")
    meta = res[0].get("meta", {})
    price = meta.get("regularMarketPrice")
    if price is None:
        raise ValueError("regularMarketPrice bulunamadı")
    prev_close = meta.get("previousClose") or meta.get("chartPreviousClose")
    change_pct = 0.0
    if prev_close and prev_close > 0:
        change_pct = round(((price - prev_close) / prev_close) * 100.0, 2)
    return float(price), float(change_pct)


def fetch_bist100(timeout: float = DEFAULT_TIMEOUT) -> Tuple[float, float]:
    """BIST 100 endeksini Yahoo Finance üzerinden çeker."""
    url = "https://query1.finance.yahoo.com/v8/finance/chart/XU100.IS?interval=1d&range=1d"
    raw = http_get(url, timeout=timeout)
    return parse_yahoo_chart(raw)


def _fetch_truncgil_currency(code: str, timeout: float = DEFAULT_TIMEOUT) -> Tuple[float, float]:
    """Truncgil Finans API'den belirtilen döviz (ör. USD, EUR) satış kurunu çeker."""
    url = "https://finans.truncgil.com/today.json"
    raw = http_get(url, timeout=timeout)
    data = json.loads(raw.decode("utf-8"))
    item = data.get(code, {})
    satis_str = item.get("Satış") or item.get("satis") or item.get("Selling")
    if not satis_str:
        raise ValueError(f"Truncgil {code} Satış değeri bulunamadı")
    price = float(str(satis_str).replace(".", "").replace(",", ".")) if "." in str(satis_str) and "," in str(satis_str) else float(str(satis_str).replace(",", "."))
    degisim_str = str(item.get("Değişim", "0")).replace("%", "").replace(",", ".").strip()
    try:
        change_pct = round(float(degisim_str), 2)
    except ValueError:
        change_pct = 0.0
    return price, change_pct


def _fetch_tcmb_currency(code: str, timeout: float = DEFAULT_TIMEOUT) -> Tuple[float, float]:
    """TCMB XML servisinden belirtilen dövizin (ör. USD, EUR) gösterge kurunu çeker."""
    url = "https://www.tcmb.gov.tr/kurlar/today.xml"
    raw = http_get(url, timeout=timeout)
    root = ET.fromstring(raw)
    for curr in root.findall("Currency"):
        if curr.get("Kod") == code or curr.get("CurrencyCode") == code:
            selling = curr.findtext("ForexSelling") or curr.findtext("BanknoteSelling")
            if selling:
                return round(float(selling.replace(",", ".")), 4), 0.0
    raise ValueError(f"TCMB XML içinde {code} bulunamadı")


def _fetch_fx_try(code: str, yahoo_symbol: str, timeout: float = DEFAULT_TIMEOUT) -> Tuple[float, float]:
    """Döviz/TRY kurunu Truncgil -> TCMB XML -> Yahoo Finance sırasıyla çeker."""
    try:
        return _fetch_truncgil_currency(code, timeout=timeout)
    except Exception:
        try:
            return _fetch_tcmb_currency(code, timeout=timeout)
        except Exception:
            url = f"https://query1.finance.yahoo.com/v8/finance/chart/{yahoo_symbol}?interval=1d&range=1d"
            raw = http_get(url, timeout=timeout)
            return parse_yahoo_chart(raw)


def fetch_usd_try_truncgil(timeout: float = DEFAULT_TIMEOUT) -> Tuple[float, float]:
    """USD/TRY kurunu Truncgil Finans API'den çeker."""
    return _fetch_truncgil_currency("USD", timeout=timeout)


def fetch_usd_try_tcmb(timeout: float = DEFAULT_TIMEOUT) -> Tuple[float, float]:
    """USD/TRY gösterge kurunu TCMB XML servisinden çeker (Fallback)."""
    return _fetch_tcmb_currency("USD", timeout=timeout)


def fetch_usd_try(timeout: float = DEFAULT_TIMEOUT) -> Tuple[float, float]:
    """USD/TRY kurunu çeker (Truncgil -> TCMB XML -> Yahoo Finance fallback zinciri)."""
    return _fetch_fx_try("USD", "USDTRY=X", timeout=timeout)


def fetch_eur_try_truncgil(timeout: float = DEFAULT_TIMEOUT) -> Tuple[float, float]:
    """EUR/TRY kurunu Truncgil Finans API'den çeker."""
    return _fetch_truncgil_currency("EUR", timeout=timeout)


def fetch_eur_try_tcmb(timeout: float = DEFAULT_TIMEOUT) -> Tuple[float, float]:
    """EUR/TRY gösterge kurunu TCMB XML servisinden çeker (Fallback)."""
    return _fetch_tcmb_currency("EUR", timeout=timeout)


def fetch_eur_try(timeout: float = DEFAULT_TIMEOUT) -> Tuple[float, float]:
    """EUR/TRY kurunu çeker (Truncgil -> TCMB XML -> Yahoo Finance fallback zinciri)."""
    return _fetch_fx_try("EUR", "EURTRY=X", timeout=timeout)


def fetch_gram_altin_truncgil(timeout: float = DEFAULT_TIMEOUT) -> Tuple[float, float]:
    """Gram Altın fiyatını Truncgil Finans API'den çeker."""
    url = "https://finans.truncgil.com/today.json"
    raw = http_get(url, timeout=timeout)
    data = json.loads(raw.decode("utf-8"))
    gold = data.get("gram-altin") or data.get("gram_altin") or {}
    satis_str = gold.get("Satış") or gold.get("satis")
    if not satis_str:
        raise ValueError("Truncgil gram-altin Satış bulunamadı")
    clean_val = str(satis_str).replace(".", "").replace(",", ".") if "." in str(satis_str) and "," in str(satis_str) else str(satis_str).replace(",", ".")
    price = round(float(clean_val), 2)
    degisim_str = str(gold.get("Değişim", "0")).replace("%", "").replace(",", ".").strip()
    try:
        change_pct = round(float(degisim_str), 2)
    except ValueError:
        change_pct = 0.0
    return price, change_pct


def fetch_gram_altin(usd_try_val: Optional[float] = None, timeout: float = DEFAULT_TIMEOUT) -> Tuple[float, float]:
    """Gram Altın fiyatını çeker (Truncgil -> Yahoo Ons Altın * USD / 31.1035 fallback)."""
    try:
        return fetch_gram_altin_truncgil(timeout=timeout)
    except Exception:
        # Fallback: Yahoo Finance GC=F (Ons Altın USD)
        url = "https://query1.finance.yahoo.com/v8/finance/chart/GC=F?interval=1d&range=1d"
        raw = http_get(url, timeout=timeout)
        ons_usd, change_pct = parse_yahoo_chart(raw)
        if not usd_try_val:
            raise ValueError("USD/TRY değeri yok; ons altın TL'ye çevrilemez")
        usd = usd_try_val
        gram_try = round((ons_usd * usd) / 31.1035, 2)
        return gram_try, change_pct


def fetch_btc_usd(timeout: float = DEFAULT_TIMEOUT) -> Tuple[float, float]:
    """Bitcoin (BTC/USD) fiyatını Yahoo Finance üzerinden çeker."""
    url = "https://query1.finance.yahoo.com/v8/finance/chart/BTC-USD?interval=1d&range=1d"
    raw = http_get(url, timeout=timeout)
    return parse_yahoo_chart(raw)


def _warn_source(source: str, exc: BaseException) -> None:
    """Sessiz kaynak arızası: yalnız kaynak adı ve hata türü stderr'e (JSON çıktısı ve ayrıntı/URL değişmez)."""
    print(f"[UYARI] kaynak={source} hata={type(exc).__name__}", file=sys.stderr)


def _collect_market_item(
    key: str,
    label: str,
    fetcher: Callable[[], Tuple[float, float]],
    prev_markets: Dict[str, Dict[str, Any]],
    now_iso: str,
    decimals: int = 2,
) -> Dict[str, Any]:
    """Tek bir piyasa kalemini çeker; hata durumunda önceki veriyi stale: true ile korur."""
    try:
        val, chg = fetcher()
        return {
            "key": key,
            "label": label,
            "value": round(val, decimals),
            "change_pct": chg,
            "as_of": now_iso,
            "stale": False,
        }
    except Exception as exc:
        _warn_source(f"piyasa:{key}", exc)
        prev = prev_markets.get(key)
        if prev:
            p = dict(prev)
            p["stale"] = True
            return p
        return {
            "key": key,
            "label": label,
            "value": 0.0,
            "change_pct": 0.0,
            "as_of": now_iso,
            "stale": True,
        }


def collect_markets(
    prev_markets: Dict[str, Dict[str, Any]],
    now_iso: str,
    timeout: float = DEFAULT_TIMEOUT,
    market_4: str = "EUR/TRY",
) -> List[Dict[str, Any]]:
    """4 temel piyasa verisini toplar: bist100, usd_try, gram_altin ve seçili 4. kalem.

    Başarısız olan kaynak için önceki veri stale: true ile korunur.
    """
    bist = _collect_market_item("bist100", "BIST 100", lambda: fetch_bist100(timeout=timeout), prev_markets, now_iso, decimals=2)
    usd = _collect_market_item("usd_try", "USD/TRY", lambda: fetch_usd_try(timeout=timeout), prev_markets, now_iso, decimals=4)
    usd_val = usd.get("value") if usd.get("value") else None
    gram = _collect_market_item("gram_altin", "Gram Altın", lambda: fetch_gram_altin(usd_try_val=usd_val, timeout=timeout), prev_markets, now_iso, decimals=2)

    if market_4.strip().upper() == "BTC/USD":
        item4 = _collect_market_item("btc_usd", "BTC/USD", lambda: fetch_btc_usd(timeout=timeout), prev_markets, now_iso, decimals=2)
    else:
        item4 = _collect_market_item("eur_try", "EUR/TRY", lambda: fetch_eur_try(timeout=timeout), prev_markets, now_iso, decimals=4)

    return [bist, usd, gram, item4]


# ----------------------------------------------------------------------
# Haber Veri Çekicileri (News)
# ----------------------------------------------------------------------


def fetch_news_from_ahbar(ahbar_path: str, max_items: int = 3) -> List[Dict[str, str]]:
    """Yerel Ahbar JSON dosyasından (latest.tr.json) haberleri çeker."""
    if not os.path.exists(ahbar_path):
        return []

    with open(ahbar_path, "r", encoding="utf-8") as f:
        data = json.load(f)

    items = data.get("items", [])
    news_list: List[Dict[str, str]] = []

    for item in items:
        title = item.get("headline") or item.get("original_title") or item.get("title")
        if not title:
            continue
        source = item.get("source_name") or "Ahbar"
        url = item.get("url") or ""
        pub = item.get("published_at") or item.get("issue_date") or ""
        news_list.append({
            "title": str(title).strip(),
            "source": str(source).strip(),
            "url": str(url).strip(),
            "published_at": str(pub).strip(),
        })
        if len(news_list) >= max_items:
            break

    return news_list


def fetch_news_from_rss(max_items: int = 3, timeout: float = DEFAULT_TIMEOUT) -> List[Dict[str, str]]:
    """TRT Haber / AA RSS beslemelerinden haberleri çeker."""
    rss_urls = [
        ("TRT Haber", "https://www.trthaber.com/sondakika_articles.rss"),
        ("AA", "https://www.aa.com.tr/tr/rss/default?cat=guncel"),
        ("NTV", "https://www.ntv.com.tr/gundem.rss"),
    ]

    news_list: List[Dict[str, str]] = []

    for source_name, url in rss_urls:
        try:
            raw = http_get(url, timeout=timeout)
            root = ET.fromstring(raw)
            channel = root.find("channel")
            if channel is None:
                continue
            for item in channel.findall("item"):
                title = item.findtext("title")
                link = item.findtext("link")
                pub_date = item.findtext("pubDate") or ""
                if title and link:
                    news_list.append({
                        "title": title.strip(),
                        "source": source_name,
                        "url": link.strip(),
                        "published_at": pub_date.strip(),
                    })
                    if len(news_list) >= max_items:
                        return news_list
        except Exception as exc:
            _warn_source(f"haber-rss:{source_name}", exc)
            continue

    return news_list


def collect_news(
    ahbar_path: str,
    prev_news: List[Dict[str, str]],
    now_iso: str,
    timeout: float = DEFAULT_TIMEOUT,
    max_items: int = 3,
) -> List[Dict[str, str]]:
    """En çok 3 haber başlığı toplar (önce RSS, eksik kalırsa yerel Ahbar yedeği, başarısızsa prev_news)."""
    collected: List[Dict[str, str]] = []

    # 1. RSS (TRT Haber / AA) birincil
    try:
        collected.extend(fetch_news_from_rss(max_items=max_items, timeout=timeout))
    except Exception as exc:
        _warn_source("haber-rss", exc)

    # 2. Eğer 3'ten azsa yerel Ahbar arşivi ile tamamla
    if len(collected) < max_items:
        needed = max_items - len(collected)
        try:
            ahbar_items = fetch_news_from_ahbar(ahbar_path, max_items=needed)
            # URL tekilleştirme
            existing_urls = {item["url"] for item in collected if item.get("url")}
            for a_item in ahbar_items:
                if a_item.get("url") not in existing_urls:
                    collected.append(a_item)
                    if len(collected) >= max_items:
                        break
        except Exception as exc:
            _warn_source("haber-ahbar", exc)

    # 3. Eğer hiç haber alınamadıysa önceki haberleri koru
    if not collected and prev_news:
        return prev_news[:max_items]

    return collected[:max_items]


# ----------------------------------------------------------------------
# Ana Toplayıcı ve Atomik Dosya Yazıcı
# ----------------------------------------------------------------------


def read_previous_brief(path: str) -> Tuple[Dict[str, Dict[str, Any]], List[Dict[str, str]]]:
    """Var olan daily-brief.json dosyasından önceki piyasa ve haber verilerini okur."""
    if not os.path.exists(path):
        return {}, []

    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        markets_dict: Dict[str, Dict[str, Any]] = {}
        for m in data.get("markets", []):
            if isinstance(m, dict) and all(k in m for k in _MARKET_KEYS):
                markets_dict[m["key"]] = m
        news_list = data.get("news", [])
        return markets_dict, news_list if isinstance(news_list, list) else []
    except Exception:
        return {}, []


def atomic_write_json(filepath: str, payload: Dict[str, Any]) -> None:
    """JSON verisini geçici dosyaya yazıp os.replace ile atomik olarak hedefe koyar."""
    target_path = pathlib.Path(filepath).resolve()
    target_dir = target_path.parent
    target_dir.mkdir(parents=True, exist_ok=True)

    # Geçici dosyayı hedef dizin içinde oluştur (aynı dosya sisteminde atomic rename için şart)
    fd, tmp_path_str = tempfile.mkstemp(dir=str(target_dir), prefix="brief_tmp_", suffix=".json")
    tmp_path = pathlib.Path(tmp_path_str)

    try:
        with open(fd, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, target_path)
    except Exception:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
        raise


def run_daily_brief(
    output_path: str = "data/daily-brief.json",
    ahbar_path: Optional[str] = None,
    timeout: float = DEFAULT_TIMEOUT,
    expires_minutes: int = 30,
    dry_run: bool = False,
    market_4: Optional[str] = None,
    root: Optional[pathlib.Path] = None,
) -> Dict[str, Any]:
    """Günlük bakış verilerini toplar ve hedefe yazar."""
    cfg = load_daily_brief_config(root) if (ahbar_path is None or market_4 is None) else {}
    resolved_ahbar = ahbar_path if ahbar_path is not None else cfg["ahbar_path"]
    resolved_m4 = market_4 if market_4 is not None else cfg["market_4"]

    prev_markets, prev_news = read_previous_brief(output_path)

    now = datetime.datetime.now(datetime.timezone.utc)
    now_iso = now.isoformat()
    expires_iso = (now + datetime.timedelta(minutes=expires_minutes)).isoformat()

    markets = collect_markets(prev_markets, now_iso=now_iso, timeout=timeout, market_4=resolved_m4)
    news = collect_news(resolved_ahbar, prev_news, now_iso=now_iso, timeout=timeout, max_items=3)

    payload: Dict[str, Any] = {
        "generated_at": now_iso,
        "expires_at": expires_iso,
        "news": news,
        "markets": markets,
    }

    if not dry_run:
        atomic_write_json(output_path, payload)

    return payload


def main() -> int:
    parser = argparse.ArgumentParser(description="Masa Günlük Bakış veri toplayıcı")
    parser.add_argument(
        "--output",
        default="data/daily-brief.json",
        help="Çıktı JSON dosya yolu (varsayılan: data/daily-brief.json)",
    )
    parser.add_argument(
        "--ahbar-path",
        default=None,
        help="Ahbar JSON dosya yolu (varsayılan: masa.toml [daily_brief].ahbar_path)",
    )
    parser.add_argument(
        "--market-4",
        default=None,
        choices=list(_VALID_MARKET_4),
        help="4. piyasa kalemi (varsayılan: masa.toml [daily_brief].market_4)",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=DEFAULT_TIMEOUT,
        help="Kaynak başına zaman aşımı (saniye, varsayılan: 5.0)",
    )
    parser.add_argument(
        "--expires-minutes",
        type=int,
        default=30,
        help="Geçerlilik süresi (dakika, varsayılan: 30)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Dosyaya yazmadan sonucu konsola basar",
    )

    args = parser.parse_args()

    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass

    try:
        brief = run_daily_brief(
            output_path=args.output,
            ahbar_path=args.ahbar_path,
            timeout=args.timeout,
            expires_minutes=args.expires_minutes,
            dry_run=args.dry_run,
            market_4=args.market_4,
        )
        if args.dry_run:
            print(json.dumps(brief, ensure_ascii=False, indent=2))
        else:
            print(f"[OK] Günlük bakış başarıyla yazıldı: {args.output}")
            print(f"     Haberler: {len(brief['news'])}, Piyasalar: {len(brief['markets'])}")
        return 0
    except Exception as exc:
        print(f"[HATA] Günlük bakış toplanırken hata oluştu: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())

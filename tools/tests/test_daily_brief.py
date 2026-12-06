"""tools/tests/test_daily_brief.py - Günlük Bakış veri toplayıcı birim testleri.

Ağ çağrıları sahtelenir; gerçek ağa çıkılmaz.
Kapsanan durumlar:
1. Ağ var (tüm kaynaklar başarılı)
2. Ağ yok (hiçbir kaynak yanıt vermiyor)
3. Tek kaynak düşmüş (eski değer stale: true ile korunur)
4. Bozuk JSON / XML yanıtları
5. Yazma sırasında hata (atomik koruma, yarım dosya kalmaz)
6. Türkçe karakterlerin (UTF-8) tam korunması
7. Şema uyumluluğu
"""

import datetime
import json
import os
import pathlib
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch
import urllib.error

# tools dizinini sys.path'e ekle
TOOLS_DIR = pathlib.Path(__file__).resolve().parent.parent
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import daily_brief


# Örnek sahte yanıtlar
SAMPLE_YAHOO_XU100 = {
    "chart": {
        "result": [
            {
                "meta": {
                    "currency": "TRY",
                    "symbol": "XU100.IS",
                    "regularMarketPrice": 9876.54,
                    "previousClose": 9700.00,
                }
            }
        ]
    }
}

SAMPLE_YAHOO_BTC = {
    "chart": {
        "result": [
            {
                "meta": {
                    "currency": "USD",
                    "symbol": "BTC-USD",
                    "regularMarketPrice": 89500.00,
                    "previousClose": 88000.00,
                }
            }
        ]
    }
}

SAMPLE_TRUNCGIL = {
    "Update_Date": "2026-11-14 18:00:00",
    "USD": {
        "Satış": "34,4250",
        "Tür": "Döviz",
        "Değişim": "%0,35",
    },
    "EUR": {
        "Satış": "36,8120",
        "Tür": "Döviz",
        "Değişim": "%0,25",
    },
    "gram-altin": {
        "Satış": "3.015,50",
        "Tür": "Altın",
        "Değişim": "%0,82",
    },
}

SAMPLE_TCMB_XML = b"""<?xml version="1.0" encoding="UTF-8"?>
<Tarih_Date Tarih="14.11.2026" Date="11/14/2026" Bulten_No="2026/220">
    <Currency CrossOrder="0" Kod="USD" CurrencyCode="USD">
        <Unit>1</Unit>
        <Isim>ABD DOLARI</Isim>
        <CurrencyName>US DOLLAR</CurrencyName>
        <ForexBuying>34.3800</ForexBuying>
        <ForexSelling>34.4420</ForexSelling>
    </Currency>
</Tarih_Date>
"""

SAMPLE_AHBAR_JSON = {
    "issue_number": 10,
    "date": "2026-11-14",
    "items": [
        {
            "headline": "Türkçe Başlık: Yapay Zekâ ve Dağıtık Sistemler İncelemesi",
            "source_name": "Ahbar",
            "url": "https://example.com/haber1",
            "published_at": "2026-11-14T10:00:00Z",
        },
        {
            "headline": "Çiğdem ve Iğdır Gözlemleri: Şiirsel Yaklaşım",
            "source_name": "Ahbar Edebiyat",
            "url": "https://example.com/haber2",
            "published_at": "2026-11-14T11:00:00Z",
        },
    ],
}


class TestDailyBrief(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.output_file = os.path.join(self.temp_dir.name, "daily-brief.json")
        self.ahbar_file = os.path.join(self.temp_dir.name, "latest.tr.json")

    def tearDown(self):
        self.temp_dir.cleanup()

    def _write_ahbar(self, data):
        with open(self.ahbar_file, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)

    @patch("daily_brief.http_get")
    def test_all_network_ok(self, mock_http_get):
        """Tüm kaynaklar başarılı olduğunda doğru ve eksiksiz çıktı üretilmeli."""
        self._write_ahbar(SAMPLE_AHBAR_JSON)

        def side_effect(url, timeout=5.0):
            if "XU100.IS" in url:
                return json.dumps(SAMPLE_YAHOO_XU100).encode("utf-8")
            elif "BTC-USD" in url:
                return json.dumps(SAMPLE_YAHOO_BTC).encode("utf-8")
            elif "truncgil" in url:
                return json.dumps(SAMPLE_TRUNCGIL).encode("utf-8")
            elif "trthaber" in url:
                return b"<rss><channel><item><title>TRT Haber</title><link>https://trt.com/1</link></item></channel></rss>"
            raise urllib.error.URLError("Not found")

        mock_http_get.side_effect = side_effect

        payload = daily_brief.run_daily_brief(
            output_path=self.output_file,
            ahbar_path=self.ahbar_file,
            timeout=5.0,
            expires_minutes=30,
        )

        self.assertTrue(os.path.exists(self.output_file))
        self.assertIn("generated_at", payload)
        self.assertIn("expires_at", payload)

        # Markets denetimi: tam 4 eleman olmalı (varsayılan 4. kalem EUR/TRY)
        markets = payload["markets"]
        self.assertEqual(len(markets), 4)
        keys = [m["key"] for m in markets]
        self.assertEqual(keys, ["bist100", "usd_try", "gram_altin", "eur_try"])

        for m in markets:
            self.assertFalse(m["stale"], f"{m['key']} bayat olmamalı")
            self.assertGreater(m["value"], 0.0)
            self.assertIsInstance(m["change_pct"], float)

        # BIST 100 değeri doğrulaması
        bist = next(m for m in markets if m["key"] == "bist100")
        self.assertEqual(bist["value"], 9876.54)
        self.assertEqual(bist["label"], "BIST 100")

        # News denetimi: <= 3 eleman
        news = payload["news"]
        self.assertLessEqual(len(news), 3)
        self.assertGreaterEqual(len(news), 2)
        # RSS birincil: TRT Haber başta, yerel Ahbar ile tamamlanır
        self.assertEqual(news[0]["title"], "TRT Haber")
        self.assertEqual(news[1]["title"], "Türkçe Başlık: Yapay Zekâ ve Dağıtık Sistemler İncelemesi")

    @patch("daily_brief.http_get")
    def test_rss_down_falls_back_to_ahbar(self, mock_http_get):
        """RSS erişilemezse yerel Ahbar arşivi yedek olarak kullanılmalı."""
        self._write_ahbar(SAMPLE_AHBAR_JSON)
        mock_http_get.side_effect = urllib.error.URLError("Ağ yok")
        news = daily_brief.collect_news(self.ahbar_file, [], now_iso="2026-11-14T12:00:00Z", timeout=5.0)
        self.assertGreaterEqual(len(news), 1)
        self.assertEqual(news[0]["title"], "Türkçe Başlık: Yapay Zekâ ve Dağıtık Sistemler İncelemesi")

    @patch("daily_brief.http_get")
    def test_no_network_no_previous(self, mock_http_get):
        """Hiç ağ ve önceki veri yokken çökmemeli; markets[4] stale: true ile dönmeli."""
        mock_http_get.side_effect = urllib.error.URLError("Ağ bağlantısı yok")

        # Ahbar dosyası da yok
        payload = daily_brief.run_daily_brief(
            output_path=self.output_file,
            ahbar_path="non_existent_ahbar.json",
            timeout=5.0,
        )

        self.assertTrue(os.path.exists(self.output_file))
        markets = payload["markets"]
        self.assertEqual(len(markets), 4)
        for m in markets:
            self.assertTrue(m["stale"])
            self.assertEqual(m["value"], 0.0)

        self.assertEqual(payload["news"], [])

    @patch("daily_brief.http_get")
    def test_single_source_dropped_preserves_previous(self, mock_http_get):
        """Tek bir kaynak çöktüğünde önceki değeri stale: true olarak korunmalı."""
        # Önceki veriyi oluştur
        prev_data = {
            "generated_at": "2026-11-14T12:00:00Z",
            "expires_at": "2026-11-14T12:30:00Z",
            "news": [
                {
                    "title": "Eski Önemli Haber",
                    "source": "Ahbar",
                    "url": "https://example.com/eski",
                    "published_at": "2026-11-14T11:00:00Z",
                }
            ],
            "markets": [
                {
                    "key": "bist100",
                    "label": "BIST 100",
                    "value": 9500.0,
                    "change_pct": 1.2,
                    "as_of": "2026-11-14T12:00:00Z",
                    "stale": False,
                },
                {
                    "key": "usd_try",
                    "label": "USD/TRY",
                    "value": 34.2,
                    "change_pct": 0.1,
                    "as_of": "2026-11-14T12:00:00Z",
                    "stale": False,
                },
                {
                    "key": "gram_altin",
                    "label": "Gram Altın",
                    "value": 3000.0,
                    "change_pct": 0.5,
                    "as_of": "2026-11-14T12:00:00Z",
                    "stale": False,
                },
                {
                    "key": "eur_try",
                    "label": "EUR/TRY",
                    "value": 36.5,
                    "change_pct": -0.2,
                    "as_of": "2026-11-14T12:00:00Z",
                    "stale": False,
                },
            ],
        }
        with open(self.output_file, "w", encoding="utf-8") as f:
            json.dump(prev_data, f, ensure_ascii=False)

        # Yeni çağrıda BIST 100 çöksün, diğerleri başarılı olsun
        def side_effect(url, timeout=5.0):
            if "XU100.IS" in url:
                raise urllib.error.HTTPError(url, 500, "Internal Server Error", {}, None)
            elif "truncgil" in url:
                return json.dumps(SAMPLE_TRUNCGIL).encode("utf-8")
            raise urllib.error.URLError("Not found")

        mock_http_get.side_effect = side_effect

        payload = daily_brief.run_daily_brief(
            output_path=self.output_file,
            ahbar_path="non_existent_ahbar.json",
            timeout=5.0,
        )

        markets = payload["markets"]
        bist = next(m for m in markets if m["key"] == "bist100")
        self.assertTrue(bist["stale"], "Düşen kaynak stale: true olmalı")
        self.assertEqual(bist["value"], 9500.0, "Eski değer korunmalı")
        self.assertEqual(bist["as_of"], "2026-11-14T12:00:00Z", "Eski zaman damgası korunmalı")

        # Diğer kaynaklar güncellenmiş olmalı
        eur = next(m for m in markets if m["key"] == "eur_try")
        self.assertFalse(eur["stale"])
        self.assertEqual(eur["value"], 36.812)

        usd = next(m for m in markets if m["key"] == "usd_try")
        self.assertFalse(usd["stale"])

        # Ahbar yokken ve RSS yokken önceki haber korunmalı
        self.assertEqual(len(payload["news"]), 1)
        self.assertEqual(payload["news"][0]["title"], "Eski Önemli Haber")

    @patch("daily_brief.http_get")
    def test_corrupt_json_and_xml(self, mock_http_get):
        """Bozuk JSON ve XML yanıtları toplayıcıyı çökertmemeli."""
        mock_http_get.return_value = b"{corrupted invalid json and xml <???"

        payload = daily_brief.run_daily_brief(
            output_path=self.output_file,
            ahbar_path="non_existent.json",
            timeout=5.0,
        )

        self.assertEqual(len(payload["markets"]), 4)
        for m in payload["markets"]:
            self.assertTrue(m["stale"])

    def test_atomic_write_failure_cleanup(self):
        """Yazma sırasında hata oluşursa geçici dosya temizlenmeli ve hedef bozulmamalı."""
        initial_content = {"test": "guaranteed"}
        with open(self.output_file, "w", encoding="utf-8") as f:
            json.dump(initial_content, f)

        # os.replace sırasında hata fırlat
        with patch("os.replace", side_effect=OSError("Disk write failed")):
            with self.assertRaises(OSError):
                daily_brief.atomic_write_json(self.output_file, {"test": "new_corrupt"})

        # Orijinal dosya sağlam kalmalı
        with open(self.output_file, "r", encoding="utf-8") as f:
            content = json.load(f)
        self.assertEqual(content, initial_content)

        # Geçici dosya kalmamalı
        tmp_files = list(pathlib.Path(self.temp_dir.name).glob("brief_tmp_*"))
        self.assertEqual(len(tmp_files), 0, "Geçici dosya arkada kalmamalı")

    @patch("daily_brief.http_get")
    def test_turkish_characters_encoding(self, mock_http_get):
        """Türkçe karakterler (ğ, ü, ş, ı, ö, ç, İ) doğru encode/decode edilmeli."""
        turkish_ahbar = {
            "items": [
                {
                    "headline": "İstanbul ve İzmir'de Sağanak Yağış: Çiğli, Kadıköy, Şişli",
                    "source_name": "TRT Haber",
                    "url": "https://trt.com/hava",
                    "published_at": "2026-11-14T15:00:00Z",
                }
            ]
        }
        self._write_ahbar(turkish_ahbar)
        mock_http_get.side_effect = urllib.error.URLError("No network")

        daily_brief.run_daily_brief(
            output_path=self.output_file,
            ahbar_path=self.ahbar_file,
            timeout=5.0,
        )

        with open(self.output_file, "r", encoding="utf-8") as f:
            data = json.load(f)

        self.assertEqual(data["news"][0]["title"], "İstanbul ve İzmir'de Sağanak Yağış: Çiğli, Kadıköy, Şişli")
        self.assertEqual(data["markets"][0]["label"], "BIST 100")
        self.assertEqual(data["markets"][2]["label"], "Gram Altın")

    def test_http_get_uses_5s_timeout(self):
        """http_get urlopen'a 5 sn zaman aşımı geçirmeli (ağa çıkılmaz)."""
        fake = MagicMock()
        fake.__enter__.return_value.read.return_value = b"{}"
        with patch("daily_brief.urllib.request.urlopen", return_value=fake) as uo:
            daily_brief.http_get("https://example.invalid/x")
        self.assertEqual(uo.call_args.kwargs["timeout"], 5.0)
        self.assertEqual(daily_brief.DEFAULT_TIMEOUT, 5.0)

    @patch("daily_brief.http_get")
    def test_output_matches_schema(self, mock_http_get):
        """Çıktı protocol/schema/daily_brief.json ile uyumlu (alan, tip, sayı sınırı)."""
        mock_http_get.side_effect = urllib.error.URLError("yok")
        self._write_ahbar(SAMPLE_AHBAR_JSON)
        payload = daily_brief.run_daily_brief(
            output_path=self.output_file, ahbar_path=self.ahbar_file)
        schema = json.loads((TOOLS_DIR.parent / "protocol" / "schema" / "daily_brief.json")
                            .read_text(encoding="utf-8"))
        self.assertEqual(set(payload), set(schema["required"]))
        self.assertLessEqual(len(payload["news"]), schema["properties"]["news"]["maxItems"])
        self.assertEqual(len(payload["markets"]), 4)
        mreq = set(schema["properties"]["markets"]["items"]["required"])
        nreq = set(schema["properties"]["news"]["items"]["required"])
        for m in payload["markets"]:
            self.assertEqual(set(m), mreq)
            self.assertIsInstance(m["value"], (int, float))
            self.assertIsInstance(m["stale"], bool)
        for n in payload["news"]:
            self.assertEqual(set(n), nreq)
        self.assertEqual([m["key"] for m in payload["markets"]],
                         ["bist100", "usd_try", "gram_altin", "eur_try"])
        datetime.datetime.fromisoformat(payload["generated_at"])
        datetime.datetime.fromisoformat(payload["expires_at"])

    @patch("daily_brief.http_get")
    def test_write_failure_returns_error_and_keeps_old_file(self, mock_http_get):
        """Yazma hatasında main 1 döner, eski dosya bozulmaz."""
        mock_http_get.side_effect = urllib.error.URLError("yok")
        with open(self.output_file, "w", encoding="utf-8") as f:
            json.dump({"eski": "sağlam"}, f)
        argv = ["daily_brief.py", "--output", self.output_file, "--ahbar-path", self.ahbar_file]
        with patch.object(sys, "argv", argv), patch("os.replace", side_effect=OSError("disk")):
            self.assertEqual(daily_brief.main(), 1)
        with open(self.output_file, "r", encoding="utf-8") as f:
            self.assertEqual(json.load(f), {"eski": "sağlam"})

    @patch("daily_brief.http_get")
    def test_gold_fallback_without_usd_raises(self, mock_http_get):
        """USD/TRY bilinmiyorsa ons altından uydurma TL değeri üretilmez."""
        mock_http_get.side_effect = urllib.error.URLError("yok")
        with self.assertRaises(Exception):
            daily_brief.fetch_gram_altin(usd_try_val=None)

    @patch("daily_brief.http_get")
    def test_p13b_7_toml_config_eur_varsayilan_ve_btcturk_yok(self, mock_http_get):
        """masa.toml Ahbar yolu & 4. kalem seçimi çalışır, btcturk yedeği çağrılmaz."""
        repo = pathlib.Path(self.temp_dir.name) / "repo"
        repo.mkdir()
        ahbar_rel = repo / "custom_ahbar.json"
        ahbar_rel.write_text(json.dumps(SAMPLE_AHBAR_JSON, ensure_ascii=False), encoding="utf-8")
        (repo / "masa.toml").write_text(
            '[daily_brief]\nahbar_path = "custom_ahbar.json"\n',
            encoding="utf-8",
        )
        cfg = daily_brief.load_daily_brief_config(repo)
        self.assertEqual(cfg["ahbar_path"], str(ahbar_rel.resolve()))
        self.assertEqual(cfg["market_4"], "EUR/TRY")

        seen_urls: list[str] = []

        def fake_get(url, timeout=5.0):
            seen_urls.append(url)
            if "BTC-USD" in url:
                return json.dumps(SAMPLE_YAHOO_BTC).encode("utf-8")
            if "truncgil" in url:
                return json.dumps(SAMPLE_TRUNCGIL).encode("utf-8")
            raise urllib.error.URLError("yok")

        mock_http_get.side_effect = fake_get

        # masa.local.toml market_4 = BTC/USD seçebilmeli ve Ahbar masa.toml yolundan okunmalı
        (repo / "masa.local.toml").write_text('[daily_brief]\nmarket_4 = "BTC/USD"\n', encoding="utf-8")
        payload_btc = daily_brief.run_daily_brief(output_path=self.output_file, root=repo)
        self.assertEqual([m["key"] for m in payload_btc["markets"]], ["bist100", "usd_try", "gram_altin", "btc_usd"])
        self.assertEqual(payload_btc["news"][0]["title"], "Türkçe Başlık: Yapay Zekâ ve Dağıtık Sistemler İncelemesi")

        # fetch_btc_usd hata durumunda btcturk'e düşmemeli (tek Yahoo çağrısı yapar)
        mock_http_get.reset_mock()
        mock_http_get.side_effect = urllib.error.URLError("yahoo kapalı")
        with self.assertRaises(urllib.error.URLError):
            daily_brief.fetch_btc_usd()
        called_urls = [c.args[0] for c in mock_http_get.call_args_list]
        self.assertEqual(len(called_urls), 1)
        self.assertIn("finance.yahoo.com", called_urls[0])
        self.assertFalse(any("btcturk" in u for u in called_urls))

        # EUR/TRY TCMB ve Yahoo fallback zinciri çalışmalı
        tcmb_eur = SAMPLE_TCMB_XML.replace(b'Kod="USD"', b'Kod="EUR"').replace(b'CurrencyCode="USD"', b'CurrencyCode="EUR"')

        def eur_tcmb_only(url, timeout=5.0):
            if "tcmb.gov.tr" in url:
                return tcmb_eur
            raise urllib.error.URLError("kapalı")

        mock_http_get.side_effect = eur_tcmb_only
        val, _ = daily_brief.fetch_eur_try()
        self.assertEqual(val, 34.442)


if __name__ == "__main__":
    unittest.main()

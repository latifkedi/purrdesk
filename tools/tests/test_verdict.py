"""soak.verdict() birim testi: her bütünlük sayacı tek başına KALDI getirir, yankı getirmez."""
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import soak  # noqa: E402

ARGS = SimpleNamespace(terminals=10, tui=False)


def make(**counters):
    t = dict(bozuk=0, kayip=0, fffd=0, kirpik=0, yabanci=0, diger=0, tekrar=0)
    t.update(counters)
    return {
        "terminals": [t],
        "samples": [{"rss_mb": {"daemon": 50, "host": 20}, "cpu_pct": {"daemon": 1, "host": 1}}] * 2,
        "echo_ms": {"p95": 5, "kopma_sonrasi_p95": 900},
        "crashes": 0,
        "zombies": 0,
    }


def saglama(res):
    return next(r for r in soak.verdict(res, ARGS) if r[0].startswith("sağlama"))


class VerdictTest(unittest.TestCase):
    def test_hepsi_sifir_gecti(self):
        self.assertTrue(all(r[3] for r in soak.verdict(make(), ARGS)))

    def test_her_sayac_tek_basina_kaldi(self):
        for k in ("bozuk", "kayip", "fffd", "kirpik", "yabanci", "diger"):
            with self.subTest(sayac=k):
                self.assertFalse(saglama(make(**{k: 1}))[3])

    def test_kapanis_yarim_kaldi(self):
        res = make()
        res["terminals"][0]["kapanis_yarim"] = True
        row = next(r for r in soak.verdict(res, ARGS) if r[0].startswith("yarım kapanış"))
        self.assertFalse(row[3])
        res["terminals"][0]["kapanis_yarim"] = False
        self.assertTrue(all(r[3] for r in soak.verdict(res, ARGS)))

    def test_tekrar_hata_degil(self):
        self.assertTrue(saglama(make(tekrar=5))[3])

    def test_kopma_sonrasi_yanki_yuksekken_gecti(self):
        res = make()
        res["echo_ms"].update(p95=5, kopma_sonrasi_n=40, kopma_sonrasi_p95=900)
        self.assertGreater(res["echo_ms"]["kopma_sonrasi_p95"], 50)
        self.assertTrue(all(r[3] for r in soak.verdict(res, ARGS)))
        res["echo_ms"]["p95"] = 80  # normal yankı eşiği aşılınca KALDI
        row = next(r for r in soak.verdict(res, ARGS) if r[0].startswith("yankı p95"))
        self.assertFalse(row[3])


if __name__ == "__main__":
    unittest.main()

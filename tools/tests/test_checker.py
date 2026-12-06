"""soak.Checker sınıflaması: gerçek koşudan (soak-20261112-151848) alınan örnekler fixture."""
import sys
import unittest
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import soak  # noqa: E402


def load(tid, seq, payload="abc"):
    return f"L{tid}|{seq}|{payload}|{zlib.crc32(f'{tid}|{seq}|{payload}'.encode()):08x}"


def feed(*lines, tid=0):
    c = soak.Checker(tid)
    toks = c.feed("\r\n".join(lines) + "\r\n")
    return c.c, toks


class CheckerTest(unittest.TestCase):
    def test_yanki_isareti_gurultu(self):
        for seg in ("@@E1@@", "@@E377@@", "@@E459@@", "@@DONE 20000@@", "@@E6@@@@E7@@"):
            with self.subTest(seg=seg):
                c, _ = feed(seg)
                self.assertEqual((c["gurultu"], c["diger"], c["kirpik"]), (1, 0, 0))

    def test_yanki_tokeni_hala_okunur(self):
        _, toks = feed("@@E12@@")
        self.assertEqual(toks, [12])

    def test_yuk_parcasi_gurultu_degil(self):
        c, _ = feed("abc|def|12345678")  # öneksiz yük kuyruğu
        self.assertEqual((c["diger"], c["gurultu"]), (1, 0))
        c, _ = feed("L0|5|abc|1234")  # öneki var, kırpık
        self.assertEqual((c["kirpik"], c["gurultu"]), (1, 0))

    def test_yanki_yukle_yapisik_diger_sayilir(self):
        c, _ = feed("@@E3@@abc|de")
        self.assertEqual((c["diger"], c["gurultu"]), (1, 0))

    def test_saglam_yuk_ok(self):
        c, _ = feed(load(0, 0), load(0, 1))
        self.assertEqual((c["ok"], c["diger"], c["gurultu"]), (2, 0, 0))
    def test_akis_sonu_tam_yuk_satiri_ok(self):
        c = soak.Checker(0)
        c.feed(load(0, 0))  # satır sonu yok
        self.assertEqual(c.c["ok"], 0)
        c.finish()
        self.assertEqual((c.c["ok"], c.rest), (1, ""))

    def test_akis_sonu_yarim_yuk_satiri_esige_girer(self):
        c = soak.Checker(0)
        c.feed(load(0, 0)[:-4])
        c.finish()
        self.assertEqual((c.c["kirpik"], c.c["ok"]), (1, 0))
        c = soak.Checker(0)
        c.feed("abc|def|1234")
        c.finish()
        self.assertEqual(c.c["diger"], 1)

    def test_akis_sonu_bos_rest_sayac_degistirmez(self):
        c = soak.Checker(0)
        c.feed("   ")
        before = dict(c.c)
        c.finish()
        self.assertEqual(c.c, before)

    def test_okuyucu_yasarken_close_finish_cagirmaz(self):
        import threading
        import time

        stop = threading.Event()
        t = soak.Term.__new__(soak.Term)
        t.pty = type("P", (), {"close": lambda self: []})()
        t.job, t.chk, t.closing, t.close_errs = None, soak.Checker(0), False, []
        t.th = threading.Thread(target=lambda: stop.wait(10), daemon=True)
        t.th.start()
        t.chk.feed(load(0, 0)[:-4])  # yarım satır rest'te
        orig = t.th.join
        t.th.join = lambda timeout=None: orig(0.05)
        t.close()
        self.assertTrue(t.kapanis_yarim)
        self.assertEqual((t.chk.c["kirpik"], t.chk.c["bozuk"], t.chk.c["kayip"]), (0, 0, 0))
        stop.set()
        time.sleep(0.05)

    def test_feed_ve_finish_es_zamanli_cift_sayim_yok(self):
        """finish(), feed() rest'i okumadan once araya girerse eski kod yarim satiri iki kez siniflar.
        Dikis: feed'in ilk isi text.count(); orada ayri thread'de finish baslatilir (rest dolu)."""
        import threading

        yuk = load(0, 0)
        c = soak.Checker(0)
        c.feed(yuk[:-4])  # yarım satır rest'te
        self.assertTrue(c.rest)
        fin = threading.Thread(target=c.finish)

        class Dikis(str):
            def count(self, *a):
                fin.start()
                fin.join(0.5)  # kilit varsa finish burada bekler; yoksa araya girer
                return str.count(self, *a)

        c.feed(Dikis(yuk[-4:] + "\r\n"))
        fin.join()
        c.finish()
        self.assertEqual((c.c["bozuk"], c.c["kayip"], c.c["kirpik"], c.c["diger"]), (0, 0, 0, 0))
        self.assertEqual(c.c["ok"], 1)


if __name__ == "__main__":
    unittest.main()

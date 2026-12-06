"""U2 Dilim 2 testleri: SQLite WAL checkpoint + online backup, süreç/terminal denetimi, boş alan ve kuru kip."""

from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
import time
from collections import namedtuple
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import guncelle  # noqa: E402
import guncelle_sistem as gs  # noqa: E402
import manifest as mf  # noqa: E402

_Disk = namedtuple("_Disk", ["total", "used", "free"])


def _yaz(kok: Path, rel: str, veri: str | bytes = "x") -> Path:
    p = kok / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(veri if isinstance(veri, bytes) else veri.encode("utf-8"))
    return p


def _paket_hazirla(kok: Path, surum: str, dosyalar: dict[str, str | bytes]) -> dict:
    for rel, icerik in dosyalar.items():
        _yaz(kok, rel, icerik)
    m = mf.manifest_uret(kok, surum=surum)
    mf.manifest_yaz(kok / mf.MANIFEST_DOSYASI, m)
    _yaz(kok, ".masa-kurulum", f"masa {surum}\n")  # kurulum işareti (guncelle.py işaretsiz hedefi reddeder)
    return m


def test_sqlite_wal_checkpoint_ve_online_backup(tmp_path: Path):
    hedef = tmp_path / "Masa"
    db = hedef / "data" / "masa.db"
    db.parent.mkdir(parents=True)
    conn = sqlite3.connect(str(db))
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("CREATE TABLE notlar (id INTEGER PRIMARY KEY, metin TEXT)")
    conn.execute("INSERT INTO notlar VALUES (1, 'Türkçe içerik ğüşiöç')")
    conn.execute("INSERT INTO notlar VALUES (2, 'ikinci satır')")
    conn.commit()
    conn.close()

    yedek = gs.sqlite_yedekle(hedef, "0.1.0")
    assert yedek is not None and yedek.is_file()
    assert yedek.parent == hedef / "data" / "yedek"
    assert yedek.name.startswith("masa.db.v0.1.0_") and yedek.name.endswith(".bak")

    # Yedekteki tüm satırlar bütünlükle okunabilmeli
    c2 = sqlite3.connect(str(yedek))
    try:
        assert c2.execute("PRAGMA quick_check").fetchone()[0] == "ok"
        satirlar = c2.execute("SELECT id, metin FROM notlar ORDER BY id").fetchall()
        assert satirlar == [(1, "Türkçe içerik ğüşiöç"), (2, "ikinci satır")]
    finally:
        c2.close()


def test_sqlite_yedek_saat_geri_giderse_cakismaz(tmp_path: Path):
    hedef = tmp_path / "Masa"
    db = hedef / "data" / "masa.db"
    db.parent.mkdir(parents=True)
    conn = sqlite3.connect(str(db))
    conn.execute("CREATE TABLE t (x INT)")
    conn.commit()
    conn.close()

    # Aynı sabit etiket verilse bile önceki .bak ezilmemeli
    b1 = gs.sqlite_yedekle(hedef, "0.1.0", etiket="20260101T000000Z")
    b2 = gs.sqlite_yedekle(hedef, "0.1.0", etiket="20260101T000000Z")
    assert b1 is not None and b2 is not None and b1 != b2
    assert b1.is_file() and b2.is_file()


def test_acik_terminal_zorla_olmadan_reddedilir(tmp_path: Path, monkeypatch):
    hedef = tmp_path / "Masa"
    hedef.mkdir()

    class _SahteSurec:
        def __init__(self, pid: int, ad: str):
            self.pid = pid
            self._ad = ad
            self.terminated = False

        def name(self) -> str:
            return self._ad

        def terminate(self) -> None:
            self.terminated = True

        def kill(self) -> None:
            self.terminated = True

    daemon = _SahteSurec(1111, "python.exe")
    term = _SahteSurec(2222, "pwsh.exe")
    monkeypatch.setattr(gs, "surecleri_tara", lambda _h: ([daemon, term], [term]))

    with pytest.raises(gs.AcikTerminalHatasi, match="pwsh.exe"):
        gs.surecleri_durdur(hedef, zorla=False, onay_sor=lambda _: False)
    assert not daemon.terminated

    # --zorla ya da onay ile durdurur
    if gs.psutil is not None:
        monkeypatch.setattr(gs.psutil, "wait_procs", lambda procs, timeout=3: (procs, []))
    uyarilar = gs.surecleri_durdur(hedef, zorla=True)
    assert uyarilar == []
    assert daemon.terminated and term.terminated


def test_gercek_hedef_sureci_durdurulur_dis_surec_korunur(tmp_path: Path, monkeypatch):
    if gs.psutil is None:
        pytest.skip("psutil yok")
    hedef = tmp_path / "Masa"
    betik = _yaz(hedef, "tools/uyku.py", "import time; time.sleep(60)\n")
    dis = _yaz(tmp_path, "dis_uyku.py", "import time; time.sleep(60)\n")
    monkeypatch.setattr(gs, "_benim_agacim", lambda: {os.getpid()})

    p_ic = subprocess.Popen([sys.executable, str(betik)])
    p_dis = subprocess.Popen([sys.executable, str(dis)])
    try:
        time.sleep(0.4)
        gs.surecleri_durdur(hedef, zorla=True)
        assert p_ic.wait(timeout=10) is not None
        assert p_dis.poll() is None
    finally:
        for p in (p_ic, p_dis):
            if p.poll() is None:
                p.kill()
                p.wait(timeout=5)


def test_yetersiz_disk_alani_guncellemeyi_bastan_durdurur(tmp_path: Path, monkeypatch):
    hedef = tmp_path / "Masa"
    kaynak = tmp_path / "v2"
    _paket_hazirla(hedef, "0.1.0", {"daemon/src/a.py": "v1"})
    _paket_hazirla(kaynak, "0.2.0", {"daemon/src/a.py": "v2_yeni"})
    monkeypatch.setattr(gs.shutil, "disk_usage", lambda _p: _Disk(1000, 990, 10))

    with pytest.raises(gs.YetersizAlanHatasi):
        guncelle.guncelle(hedef, kaynak, zorla=True)
    assert (hedef / "daemon/src/a.py").read_text(encoding="utf-8") == "v1"


def test_kuru_kip_hicbir_dosyaya_dokunmaz(tmp_path: Path):
    hedef = tmp_path / "Masa"
    kaynak = tmp_path / "v2"
    _paket_hazirla(hedef, "0.1.0", {"daemon/src/a.py": "v1", "daemon/src/eski.py": "sil"})
    _paket_hazirla(kaynak, "0.2.0", {"daemon/src/a.py": "v2", "daemon/src/yeni.py": "ek"})

    sonuc = guncelle.guncelle(hedef, kaynak, kuru=True)
    assert sonuc.kuru is True
    assert sonuc.eklenen == ["daemon/src/yeni.py"]
    assert sonuc.guncellenen == ["daemon/src/a.py"]
    assert sonuc.silinen == ["daemon/src/eski.py"]
    assert (hedef / "daemon/src/a.py").read_text(encoding="utf-8") == "v1"
    assert (hedef / "daemon/src/eski.py").exists()
    assert not (hedef / "daemon/src/yeni.py").exists()

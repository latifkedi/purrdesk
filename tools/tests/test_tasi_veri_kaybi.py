"""tasi.py: paketlenip geri yüklenen kod deposu ve SQLite dosyaları eksiksiz ve tutarlı gelmeli."""

from __future__ import annotations

import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "tools"))
sys.path.insert(0, str(REPO / "daemon" / "src"))
import tasi  # noqa: E402
import tasi_tara as tt  # noqa: E402

PAROLA = "sahte-test-parolasi"


@pytest.fixture(autouse=True)
def _yalitim(monkeypatch):
    monkeypatch.setattr(tasi, "_ajan_yollari", lambda *a: [])


def _git(*args: str, cwd: Path) -> str:
    r = subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args], cwd=cwd, check=True,
                       capture_output=True, text=True)
    return r.stdout.strip()


def _depo(yol: Path, dosya: str = "a.txt") -> Path:
    yol.mkdir(parents=True)
    _git("init", "-q", "-b", "main", cwd=yol)
    (yol / dosya).write_text("içerik\n", encoding="utf-8")
    _git("add", ".", cwd=yol)
    _git("commit", "-q", "-m", "ilk", cwd=yol)
    return yol


def _tasi(tmp_path: Path, secim: dict, *, zorla: bool = False) -> Path:
    eski, yeni = tmp_path / "eski ev", tmp_path / "yeni ev"
    p = tasi.paketle({"ev": str(eski), **secim}, tmp_path / "usb", PAROLA, credential=[])
    tasi.geri_yukle(Path(p["paket"]), ev=yeni, parola=PAROLA, zorla=zorla)
    return yeni


def test_deponun_icindeki_izlenmeyen_depo_geri_yuklenir(tmp_path):
    """`git ls-files -o` iç içe depoyu `ic/depo/` diye sonda eğik çizgiyle verir."""
    kod = _depo(tmp_path / "eski ev" / "kod" / "uygulama")
    _depo(kod / "ic" / "çalışma", "b.txt")
    yeni = _tasi(tmp_path, {"kod": [str(kod)]}) / "kod" / "uygulama"
    assert (yeni / "a.txt").is_file()
    assert (yeni / "ic" / "çalışma" / "b.txt").read_text(encoding="utf-8") == "içerik\n"
    assert _git("log", "--format=%s", cwd=yeni / "ic" / "çalışma") == "ilk"


def test_build_onekli_dallar_kaybolmaz(tmp_path):
    """Kod kökü depo değilken içindeki depoların `.git/refs/heads/build/` klasörü derleme çıktısı sayılmamalı."""
    kok = tmp_path / "eski ev" / "kod"
    d = _depo(kok / "uygulama")
    _git("checkout", "-q", "-b", "build/ozellik", cwd=d)
    (d / "c.txt").write_text("dal\n", encoding="utf-8")
    _git("add", ".", cwd=d)
    _git("commit", "-q", "-m", "dal işi", cwd=d)
    (d / "build").mkdir()
    (d / "build" / "cikti.bin").write_bytes(b"x")
    yeni = _tasi(tmp_path, {"kod": [str(kok)]}) / "kod" / "uygulama"
    assert _git("for-each-ref", "--format=%(refname:short)", "refs/heads", cwd=yeni).splitlines() == ["build/ozellik", "main"]
    assert _git("log", "-1", "--format=%s", cwd=yeni) == "dal işi"
    assert not (yeni / "build").exists()  # gerçek derleme çıktısı yine taşınmaz


def _db(yol: Path, deger: str, n: int = 200) -> sqlite3.Connection:
    yol.parent.mkdir(parents=True, exist_ok=True)
    b = sqlite3.connect(yol)
    b.execute("PRAGMA journal_mode=WAL")
    b.execute("PRAGMA wal_autocheckpoint=0")
    b.execute("CREATE TABLE t(id INTEGER PRIMARY KEY, v TEXT)")
    b.executemany("INSERT INTO t(v) VALUES(?)", [(deger * 50,)] * n)
    b.commit()
    return b


def _oku(yol: Path) -> tuple[str, set[str], int]:
    b = sqlite3.connect(yol)
    try:
        durum = b.execute("PRAGMA integrity_check").fetchone()[0]
        satir = [v for (v,) in b.execute("SELECT v FROM t")]
        return durum, {v[:1] for v in satir}, len(satir)
    finally:
        b.close()


def test_calisan_uygulamanin_wal_dosyasi_anlik_goruntuyu_bozmaz(tmp_path, monkeypatch):
    """Veritabanı anlık görüntüyle taşınır; sonradan okunan ham `-wal` üstüne oynatılırsa iki an karışır."""
    vt = tmp_path / "eski ev" / "not" / "veri.db"
    b = _db(vt, "a")
    asil = tt.sqlite_kopya

    def kopya(yol):
        veri = asil(yol)
        b.execute("PRAGMA wal_checkpoint(TRUNCATE)")  # uygulama paketleme sürerken çalışmaya devam ediyor
        b.execute("DELETE FROM t WHERE id > 20")
        b.execute("UPDATE t SET v = 'b' WHERE id <= 5")
        b.commit()
        return veri

    monkeypatch.setattr(tt, "sqlite_kopya", kopya)
    try:
        yeni = _tasi(tmp_path, {"vault": str(vt.parent)}) / "not"
    finally:
        b.close()
    assert _oku(yeni / "veri.db") == ("ok", {"a"}, 200)


def test_zorla_geri_yuklemede_hedefteki_bayat_wal_uygulanmaz(tmp_path):
    vt = tmp_path / "eski ev" / "not" / "veri.db"
    _db(vt, "a").close()
    eski_vt = tmp_path / "yeni ev" / "not" / "veri.db"
    b = _db(eski_vt, "z", 300)
    wal = Path(f"{eski_vt}-wal").read_bytes()
    b.close()
    Path(f"{eski_vt}-wal").write_bytes(wal)  # çökmüş uygulamadan kalan WAL
    yeni = _tasi(tmp_path, {"vault": str(vt.parent)}, zorla=True) / "not"
    assert _oku(yeni / "veri.db") == ("ok", {"a"}, 200)

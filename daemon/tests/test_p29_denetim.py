"""P29 bağımsız denetim: saldırgan uç noktalar (kırmızı→yeşil)."""

import json
import os
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from masa_daemon import auth
from masa_daemon import protocol as p
from masa_daemon.history.ingest import Indexer, Root, is_private
from masa_daemon.history.service import terms_of

from test_p29 import (SID, SID2, VAULT, _index, _l, _search, _session_file, assistant, db, user)  # noqa: F401


def _count(db, table="turns") -> int:
    return db.with_conn(lambda c: c.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])


@pytest.mark.parametrize("cwd", [
    "C:\\Users\\kullanici\\Documents\\ornek-vault\\.depolar\\yedek",
    "C:/Users/kullanici/ornek-vault/.depolar",
    "C:\\Users\\kullanici\\ornek-vault\\projeler\\..\\ozel\\saglik",
    "C:\\Users\\kullanici\\ornek-vault\\.\\ozel",
    "C:\\Users\\kullanici\\ORNEK-VAULT\\OZEL.\\a",
    "C:\\Users\\kullanici\\ornek-vault\\ozel \\a",
    "C:\\Users\\kullanici\\ornek-vault\\ozel\\\\a",
])
def test_ozel_depolar_varyantlari_ozeldir(cwd):
    assert is_private(cwd, VAULT), cwd


@pytest.mark.parametrize("name", ["C--kullanici-ornek-vault--depolar", "C--kullanici-ornek-vault--depolar-a", "C--kullanici-ornek-vault-ozel-a"])
def test_claude_klasor_adi_ozel(name):
    assert is_private(name, VAULT)


def test_ozel_olmayanlar_yanlis_pozitif_degil():
    for s in ("C:/ornek-vault/ozellik", "C:/ornek-vault/projeler", "C:/code/ozel", "C--code-alfa"):
        assert not is_private(s, VAULT), s


def test_depolar_oturumu_dizine_girmez(db, tmp_path):
    cfg = tmp_path / "c1"
    _session_file(cfg, SID, user("depolarsir", cwd="D:\\ornek-vault\\.depolar\\x") + assistant("Y."),
                  folder="D--ornek-vault--depolar-x")
    _session_file(cfg, SID2, user("bas") + user("sonra depolarsir2", cwd="D:\\ornek-vault\\projeler\\..\\.depolar"))
    _index(db, [Root(cfg, None)])
    assert _search(db, "depolarsir").hits == [] and _search(db, "depolarsir2").hits == []
    assert _count(db, "sessions") == 0


@pytest.mark.skipif(os.name != "nt", reason="junction yalnız Windows")
def test_junction_ozele_isaret_ederse(db, tmp_path):
    ozel = tmp_path / "ornek-vault" / "ozel"
    ozel.mkdir(parents=True)
    link = tmp_path / "kisayol"
    r = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(ozel)], capture_output=True)
    if r.returncode != 0:
        pytest.skip("junction oluşturulamadı")
    cfg = tmp_path / "c1"
    _session_file(cfg, SID, user("junctionsir", cwd=str(link)) + assistant("Y."))
    _index(db, [Root(cfg, None)])
    assert _search(db, "junctionsir").hits == []


def test_ozel_dosya_yolu_turdan_sizmaz(db, tmp_path):
    cfg = tmp_path / "c1"
    _session_file(cfg, SID, user("normal istem") + assistant("Okudum.", [
        ("Read", {"file_path": "C:\\Users\\kullanici\\ornek-vault\\ozel\\saglik\\rapor-gizlidosya.md"}),
        ("Read", {"file_path": "C:\\code\\alfa\\a.py"})]))
    _index(db, [Root(cfg, None)])
    assert _search(db, "gizlidosya").hits == []
    t = db.with_conn(lambda c: c.execute("SELECT files_json FROM turns").fetchone()[0])
    assert "gizlidosya" not in t and "a.py" in t


def test_lone_surrogate_zehirli_dosya_dizinlemeyi_durdurmaz(db, tmp_path):
    cfg = tmp_path / "c1"
    bad = '{"type":"user","cwd":"C:\\\\code\\\\alfa","message":{"content":"zehir \\ud800 kelime"}}\n'
    _session_file(cfg, SID, bad)
    _session_file(cfg, SID2, user("saglam sonraki") + assistant("Y."))
    idx = _index(db, [Root(cfg, None)])
    assert len(_search(db, "saglam").hits) == 1
    assert len(_search(db, "zehir").hits) == 1  # kirli karakter değiştirilir, oturum kaybolmaz
    assert idx.stats.files == 2


@pytest.mark.parametrize("obj", [
    {"type": "user", "timestamp": "0001-01-01T00:00:00+14:00", "message": {"content": "tarihsiz"}},
    {"type": "user", "timestamp": "9999-12-31T23:59:59-14:00", "message": {"content": "tarihsiz"}},
    {"type": "assistant", "message": {"content": [], "usage": {"input_tokens": 10 ** 30}}},
    {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Read",
                                                   "input": {"file_path": "x" * 10 ** 6}}]}},
    {"type": "user", "cwd": 5, "message": {"content": "sayi cwd"}},
])
def test_asiri_degerler_sureci_cokertmez(db, tmp_path, obj):
    cfg = tmp_path / "c1"
    _session_file(cfg, SID, user("once tarihsiz") + _l(obj) + user("sonra tarihsiz"))
    _session_file(cfg, SID2, user("diger tarihsiz") + assistant("Y."))
    _index(db, [Root(cfg, None)])  # istisna fırlatmamalı
    assert len(_search(db, "diger").hits) == 1


def test_bir_dosya_hata_verse_digerleri_dizinlenir(db, tmp_path, monkeypatch):
    cfg = tmp_path / "c1"
    _session_file(cfg, SID, user("birinci"))
    _session_file(cfg, SID2, user("ikinci"))
    orig = Indexer._ingest

    def boom(self, path, *a, **k):
        if path.stem == SID:
            raise ValueError("beklenmeyen")
        return orig(self, path, *a, **k)

    monkeypatch.setattr(Indexer, "_ingest", boom)
    _index(db, [Root(cfg, None)])
    assert len(_search(db, "ikinci").hits) == 1


@pytest.mark.parametrize("q", ["x" * 200000, "\x00", "a\x00b", "😀", pytest.param(chr(0xD800), id="vekil"), "ǅ", "ﬃ", "i\u0307stanbul", "𝔘nicode"])
def test_sorgu_uc_degerler(db, tmp_path, q):
    cfg = tmp_path / "c1"
    _session_file(cfg, SID, user("istanbul ve baska") + assistant("Y."))
    _index(db, [Root(cfg, None)])
    t0 = time.perf_counter()
    res = _search(db, q)
    assert isinstance(res.hits, list) and time.perf_counter() - t0 < 1.0
    assert all(len(t) <= 64 for t in terms_of(q))


def test_cok_terimli_sorgu_sinirli():
    assert len(terms_of(" ".join(f"t{i}" for i in range(500)))) <= 12


def test_ayrisik_unicode_esdegerligi(db, tmp_path):
    cfg = tmp_path / "c1"
    _session_file(cfg, SID, user("s\u0327eker I\u0307stanbul ğüzel") + assistant("Cok\u0327 iyi."))
    _index(db, [Root(cfg, None)])
    for q in ("şeker", "seker", "ŞEKER", "İstanbul", "istanbul", "ISTANBUL", "ıstanbul", "güzel", "guzel", "çok", "cok"):
        assert len(_search(db, q).hits) == 1, q


def test_imlec_geri_sarma_ayni_boyut_farkli_icerik(db, tmp_path):
    cfg = tmp_path / "c1"
    f = _session_file(cfg, SID, user("aaaaa eski") + assistant("E."))
    _index(db, [Root(cfg, None)])
    time.sleep(0.02)
    new = user("bbbbb yeni") + assistant("Y.")
    assert len(new) == len(f.read_text(encoding="utf-8"))
    f.write_text(new, encoding="utf-8", newline="\n")
    _index(db, [Root(cfg, None)])
    assert _search(db, "aaaaa").hits == [] and len(_search(db, "bbbbb").hits) == 1


def test_imlec_dosya_silinip_ayni_adla_gelir(db, tmp_path):
    cfg = tmp_path / "c1"
    f = _session_file(cfg, SID, user("birinci konu") + assistant("E.") + user("uzun ikinci") + assistant("E."))
    _index(db, [Root(cfg, None)])
    f.unlink()
    _index(db, [Root(cfg, None)])  # dosya yok: istisna yok
    time.sleep(0.02)
    _session_file(cfg, SID, user("yepyeni"))
    _index(db, [Root(cfg, None)])
    assert _search(db, "birinci").hits == [] and len(_search(db, "yepyeni").hits) == 1


def test_baslik_tek_satir_ve_kisa(db, tmp_path):
    cfg = tmp_path / "c1"
    _session_file(cfg, SID, user("<b>x</b>\n\n" + "u" * 5000))
    _index(db, [Root(cfg, None)])
    t = db.with_conn(lambda c: c.execute("SELECT title FROM sessions").fetchone()[0])
    assert len(t) <= 80 and "\n" not in t


def test_history_continue_okuma_kapsaminda_degil():
    assert "history.continue" not in auth.READ_COMMANDS
    assert {"history.search", "history.sessions", "history.session"} <= auth.READ_COMMANDS


def test_continue_enjeksiyon_kimligi_bulunamaz(db, tmp_path):
    import asyncio
    from types import SimpleNamespace

    from masa_daemon.history.service import setup_history
    from masa_daemon.ws_control import ControlError

    handlers: dict = {}
    app = SimpleNamespace(
        state=SimpleNamespace(config=SimpleNamespace(accounts=(), vault_root=Path("x/ornek-vault")), db=db, terminals=SimpleNamespace(terminals={}),
                              vault=SimpleNamespace(folders=lambda: {}),
                              hub=SimpleNamespace(register=lambda n, f: handlers.__setitem__(n, f))),
        router=SimpleNamespace(add_event_handler=lambda *_a: None))
    svc = setup_history(app, home=tmp_path)
    for bad in ("x; calc", SID + " && calc", "..\\..\\x", SID + "\n", "' OR 1=1 --"):
        with pytest.raises(ControlError):
            asyncio.run(handlers["history.continue"](p.HistoryContinueParams(id=bad)))
    asyncio.run(svc.stop())


def test_discover_sadece_gecerli_oturum_kimligi(db, tmp_path):
    cfg = tmp_path / "c1"
    _session_file(cfg, "x; calc", user("sahte kimlik"))
    _session_file(cfg, SID + "-kopya", user("sahte kimlik"))
    _index(db, [Root(cfg, None)])
    assert _count(db, "sessions") == 0


def test_isci_ebeveyn_olunce_durur(tmp_path):
    """Daemon sert kapanırsa dizinleyici yetim kalıp GB'lık taramayı sürdürmemeli."""
    cfg = tmp_path / "c1"
    _session_file(cfg, SID, user("yetimsir"))
    dbp = tmp_path / "w.db"
    from masa_daemon.db.register import MIGRATIONS_DIR
    from masa_daemon.db.store import Database
    Database(dbp, MIGRATIONS_DIR).close()
    job = json.dumps({"db": str(dbp), "roots": [[str(cfg), None]], "folders": {}, "parent_pid": 2 ** 22 - 7})
    src = str(Path(__file__).resolve().parents[1] / "src")
    r = subprocess.run([sys.executable, "-m", "masa_daemon.history.worker"], input=job.encode(), capture_output=True,
                       env={**os.environ, "PYTHONPATH": src}, timeout=60)
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout)["files"] == 0


def test_kill_tree_alt_surecleri_de_oldurur():
    import psutil
    from masa_daemon.history.service import kill_tree

    code = ("import subprocess,sys,time;"
            "c=subprocess.Popen([sys.executable,'-c','import time;time.sleep(60)']);"
            "print(c.pid,flush=True);time.sleep(60)")
    proc = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE)
    child = int(proc.stdout.readline())
    assert psutil.pid_exists(child)
    kill_tree(proc)
    proc.wait(timeout=10)
    deadline = time.time() + 10
    while psutil.pid_exists(child) and time.time() < deadline:
        time.sleep(0.1)
    assert not psutil.pid_exists(child)


def test_vault_adi_kodda_sabit_degil():
    import inspect
    from masa_daemon.history import ingest, service, worker
    for mod in (ingest, service, worker):
        assert "-vault" not in inspect.getsource(mod)


def test_vault_ayari_yoksa_guvenli_taraf():
    """Vault adı boş/boşluk ise filtre kapanmaz (fail-open değil): her ozel/.depolar özel sayılır."""
    for name in ("", "  ", "."):
        assert is_private("C:/Users/kullanici/ornek-vault/ozel", name)
        assert is_private("C:/Users/kullanici/herhangi/.depolar/a", name)
        assert is_private("C--kullanici-ornek-vault-ozel", name) and is_private("C--kullanici-v--depolar-a", name)
        assert not is_private("C:/Users/kullanici/ornek-vault/projeler/a", name)
        assert not is_private("C--code-alfa", name)


@pytest.mark.parametrize("vault,encoded", [
    ("İŞ Kasası", "C--kullanici----Kasas--ozel-a"),      # İ.lower() iki karakter: kodlama küçültmeden önce
    ("vault 📚", "C--kullanici-vault----ozel"),         # BMP dışı karakter UTF-16'da iki birim → iki tire
    ("Hafıza Kasası", "D--Haf-za-Kasas--ozel-x"),
])
def test_claude_kodlamasi_turkce_ve_bmp_disi(vault, encoded):
    assert is_private(encoded, vault), (vault, encoded)
    assert not is_private(encoded.replace("ozel", "projeler"), vault)


@pytest.mark.parametrize("vault", ["Hafıza Kasası", "benim vault'um", "ğüşiöç-ŞİR"])
def test_turkce_bosluklu_vault_adi(vault):
    assert is_private(f"C:\\Users\\kullanici\\{vault}\\ozel\\a", vault)
    assert is_private(f"C:/Users/kullanici/{vault}/projeler/../.depolar", vault)
    assert not is_private(f"C:/Users/kullanici/{vault}/projeler/a", vault)
    assert not is_private("C:/Users/kullanici/baska/ozel/a", vault)
    assert is_private("C--kullanici-ornek-vault-ozel-a", "ornek-vault")
    assert not is_private("C--kullanici-ornek-vault-ozel-a", vault)


def test_vault_adiyla_kodlanmis_klasor_ve_indexer(db, tmp_path):
    cfg = tmp_path / "c1"
    _session_file(cfg, SID, user("kasasir", cwd="D:\\Hafıza Kasası\\ozel\\x") + assistant("Y."),
                  folder="D--Haf-za-Kasas--ozel-x")
    idx = Indexer(db.path, vault_name="Hafıza Kasası")
    idx.run([Root(cfg, None)])
    idx.close()
    assert _search(db, "kasasir").hits == [] and _count(db, "sessions") == 0


def test_indexer_vault_ayari_yoksa_ozel_dizinlenmez(db, tmp_path):
    cfg = tmp_path / "c1"
    _session_file(cfg, SID, user("serbestsir", cwd="D:\\ornek-vault\\ozel\\x") + assistant("Y."))
    _session_file(cfg, SID2, user("acikmetin", cwd="D:\\code\\alfa") + assistant("Y."))
    idx = Indexer(db.path)
    idx.run([Root(cfg, None)])
    idx.close()
    assert _search(db, "serbestsir").hits == []
    assert len(_search(db, "acikmetin").hits) == 1


def test_worker_vault_adi_iletilir(monkeypatch, tmp_path):
    """Servis işi vault adını alt sürece verir; alan yoksa worker güvenli tarafta (boş ad) çalışır."""
    import json as _json
    from masa_daemon.history import worker
    seen: list[str] = []

    class FakeIdx:
        def __init__(self, *_a, vault_name="", **_k):
            seen.append(vault_name)

        def run(self, *_a, **_k):
            return SimpleNamespace(files=0, lines=0, bad=0, unknown=0, skipped_private=0)

        def close(self):
            pass

    monkeypatch.setattr(worker, "Indexer", FakeIdx)
    for job, want in (({"vault_name": "Hafıza Kasası"}, "Hafıza Kasası"), ({}, "")):
        job.update({"db": str(tmp_path / "x.db"), "roots": [], "parent_pid": None, "parent_ctime": None})
        monkeypatch.setattr("sys.stdin", __import__("io").StringIO(_json.dumps(job)))
        worker.main()
        assert seen[-1] == want
    assert is_private("C:/v/ozel", seen[-1])

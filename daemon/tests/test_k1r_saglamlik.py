"""K1R: SQLite busy_timeout/sayaç, kalıcı git yürütücüsü, pano yolu ayarı, MCP yol süzgeci,
salt-okuma süzgeci, daemon.json erişimi, hook kuyruğu sayacı."""

import importlib.util
import json
import logging
import os
import subprocess
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from masa_daemon import config, protocol as p
from masa_daemon.app import create_app
from masa_daemon.db import Database
from masa_daemon.git import status as git_status
from masa_daemon.runtime import write_daemon_json
from masa_daemon.vault.poller import Poller
from masa_daemon.ws_control import ControlHub, READ_ONLY_BLOCKED_EVENTS

ROOT = Path(__file__).resolve().parents[2]
TOKEN = "t0k"
HOST = "127.0.0.1:8770"


def _mcp():
    spec = importlib.util.spec_from_file_location("masa_mcp_k1r", ROOT / "tools" / "masa_mcp.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# --- B: SQLite ---

def test_busy_timeout_ayarli_ve_dusen_yazim_sayilir_loglanir(tmp_path, caplog):
    db = Database(tmp_path / "masa.db", ROOT / "migrations", tmp_path / "bk")
    assert db._conn.execute("PRAGMA busy_timeout").fetchone()[0] == 1000
    db._conn.execute("DROP TABLE activity_events")  # sonraki yazımlar sqlite3.OperationalError verir
    with caplog.at_level(logging.WARNING, logger="masa.db"):
        db.add_activity("prompt", detail={"x": 1})
        db.prune()
    assert db.dropped_quiet >= 2
    assert any("toplam" in r.getMessage() for r in caplog.records)


# --- B: git yürütücüsü ---

def test_git_yurutucusu_kalici_ve_kapanista_kapanir(tmp_path):
    ex = git_status._executor()
    assert git_status._executor() is ex
    folder = tmp_path / "repo"
    folder.mkdir()
    subprocess.run(["git", "init", "-q", str(folder)], check=True, creationflags=0x08000000)
    assert git_status.read_git_status(folder) is not None
    assert git_status.read_git_status(folder) is not None
    assert git_status._executor() is ex  # her yoklamada yeniden yaratılmaz
    git_status.shutdown_executor()
    assert git_status._EXECUTOR is None
    with pytest.raises(git_status.GitError):  # kapanıştan sonra yeni yürütücü yaratılmaz
        git_status.read_git_status(folder)
    assert git_status._EXECUTOR is None
    git_status.open_executor()  # poller.start yeniden açar
    assert git_status._executor() is not ex
    git_status.shutdown_executor()
    git_status.open_executor()


# --- B: pano yolu ---

def test_pano_yolu_ayardan_okunur_varsayilan_ayni(tmp_path):
    vault = tmp_path / "vault"
    vault.mkdir()
    hub = ControlHub(TOKEN, {HOST}, "0.1.0")
    assert Poller(vault, hub).pano_path == vault / "projeler" / "Yönetim" / "Yönetim - devir.md"  # yoksa sessizce atlanır
    assert Poller(vault, hub, board_rel="pano/ana.md").pano_path == vault / "pano" / "ana.md"
    (tmp_path / "masa.toml").write_text('[paths]\nvault_root = "vault"\nvault_board = "pano/ana.md"\n', "utf-8")
    assert config.load_config(tmp_path, 8770).vault_board == "pano/ana.md"
    for bad in ("../x.md", "/abs.md", "C:/x.md", "a//b.md", "..\\x.md", 5, ""):
        assert config._board_rel(bad) == config.DEFAULT_BOARD_REL


# --- C: MCP yol süzgeci ---

def test_mcp_vault_forbidden_tum_parcalar_ve_kacislar(tmp_path):
    mcp = _mcp()
    vault = mcp._real(tmp_path / "v")
    (vault / "ozel").mkdir(parents=True)
    forbidden = ["OZEL", "ozel/x.md", "a/ozel/b.md", "a\\ozel\\b.md", "ÖZEL/x", "projeler/.depolar/y",
                 "projeler/.DEPOLAR", "a/ozel./b.md", "a/ozel /b.md", "A/Özel/B"]
    for rel in forbidden:
        assert mcp._vault_forbidden(vault / rel, vault), rel
    for rel in ("projeler/Masa/Masa - devir.md", "ozeller/x.md", "a/ozelx/b"):
        assert not mcp._vault_forbidden(vault / rel, vault), rel
    assert not mcp._vault_forbidden(tmp_path / "baska" / "ozel", vault)  # vault dışı: kökler ayrıca denetlenir
    # '..' kaçışı: realpath sonrası ozel'e düşer
    assert mcp._vault_forbidden(mcp._real(vault / "projeler" / ".." / "ozel" / "k.md"), vault)
    # junction kaçışı: vault dışındaki bağ vault/ozel'i gösterirse realpath ozel'e çözülür
    if os.name == "nt":
        import _winapi
        link = tmp_path / "bag"
        _winapi.CreateJunction(str(vault / "ozel"), str(link))
        assert mcp._vault_forbidden(mcp._real(link / "k.md"), vault)


# --- C: salt-okuma süzgeci ---

def test_salt_okuma_hassas_alan_ve_olaylar_gitmez():
    hub = ControlHub(TOKEN, {HOST}, "0.1.0")
    hub.hidden_terminals = lambda: set()
    hub.hidden_sessions = lambda: set()
    snap = {"projects": [{"id": "a"}], "terminals": [], "agents": [], "attention": [], "restore": {"items": []},
            "notes": [{"text": "gizli link"}], "accounts": [{"email": "x@y"}], "settings": {"k": 1},
            "account_switch": {"a": 1}, "vault_root": "V", "code_root": "C"}
    out = hub.redact_result("snapshot", snap)
    assert out["notes"] == [] and out["accounts"] == [] and out["settings"] == {} and out["account_switch"] is None
    assert out["projects"] == [{"id": "a"}] and out["vault_root"] == "V" and out["code_root"] == "C"
    for ev in READ_ONLY_BLOCKED_EVENTS:
        assert ev in p.EVENTS
        assert hub._redact_event(ev, {}) is False
    assert hub._redact_event("tasks.changed", {"tasks": []}) is True


# --- C: daemon.json ---

def test_daemon_json_erisimi(tmp_path):
    path = tmp_path / "runtime" / "daemon.json"
    write_daemon_json(path, 8770, "tok", "rt")
    assert json.loads(path.read_text("utf-8")) == {"port": 8770, "pid": os.getpid(), "token": "tok", "read_token": "rt"}
    assert not list(path.parent.glob("*.tmp"))
    if os.name == "nt":
        # Windows: dosya, oluşturulduğu klasörün (kullanıcı profili altındaki data dizini) ACL mirasını alır; açık ACL yazılmaz.
        # Belgelenen varsayım: data_dir kullanıcıya özel konumdadır. Burada miras alınan erişimde herkese açık girdi olmamalı.
        acl = subprocess.run(["icacls", str(path)], capture_output=True, text=True, creationflags=0x08000000).stdout
        for broad in ("Everyone", "Authenticated Users", "BUILTIN\\Users"):
            assert broad not in acl, acl
    else:
        assert (path.stat().st_mode & 0o777) == 0o600


# --- C: hook kuyruğu ---

def test_hook_kuyrugu_tasmasi_sayilir_ve_loglanir(tmp_path, monkeypatch, caplog):
    from masa_daemon import hook_api

    (tmp_path / "masa.toml").write_text('[paths]\nvault_root = "vault"\ncode_root = "code"\n', "utf-8")
    (tmp_path / "vault").mkdir()
    (tmp_path / "code").mkdir()
    app = create_app(config.load_config(tmp_path, 8770), TOKEN)
    client = TestClient(app, base_url=f"http://{HOST}")
    monkeypatch.setattr(hook_api, "QUEUE_MAX", 0)
    body = json.dumps({"session_id": "s1", "hook_event_name": "UserPromptSubmit"})
    with caplog.at_level(logging.WARNING, logger="masa"):
        for _ in range(2):
            r = client.post("/hook/claude", content=body, headers={"host": HOST, "x-masa-token": TOKEN})
            assert r.status_code == 200
    assert app.state.hook_dropped == 2
    assert any("kuyruk dolu" in r.getMessage() for r in caplog.records)
    app.state.db.close()


# --- 1/2: MCP E4 fail-closed, ADS, 8.3, git süzgeci ---

def test_mcp_e4_filtresi_cards_ile_ayni_fail_closed():
    from masa_daemon.vault.cards import is_visible

    mcp = _mcp()
    ornekler = [
        "---\nsensitivity: E2\n---\ngovde", "---\nsensitivity: E4\n---\n", '---\n"sensitivity": E4\n---\n',
        "---\nsensitivity: [E4]\n---\n", "---\nsensitivity: E2\n", "---\ntype: devir\n---\n", "sensitivity: E2",
        "---\nsensitivity: E2\nsensitivity: E4\n---\n", "---\n  sensitivity: E2\n---\n", "---\nsensitivity: 'E3'\n---\n",
        "---\nsensitivity: E1 # not\n---\n", "---\nsensitivity: E9\n---\n", "---\nsensitivity:\n---\n",
    ]
    for t in ornekler:
        assert mcp._is_e4(t) == (not is_visible(t)), t
    for gizli in ornekler[1:9]:
        assert mcp._is_e4(gizli), gizli
    assert not mcp._is_e4(ornekler[0])


def test_mcp_ads_kisa_ad_ve_git_suzgeci(tmp_path):
    mcp = _mcp()
    vault = mcp._real(tmp_path / "v")
    (vault / "ozel").mkdir(parents=True)
    for rel in ("ozel:stream", "a/ozel::$INDEX_ALLOCATION", "x/dosya.md:gizli", "OZEL~1/x", "DEPOLA~1"):
        assert mcp._vault_forbidden(vault / rel, vault), rel
    if os.name == "nt":  # var olan uzun adın 8.3 karşılığı uzun ada çevrilip yasak sayılır
        import ctypes
        buf = ctypes.create_unicode_buffer(260)
        if ctypes.windll.kernel32.GetShortPathNameW(str(vault / "ozel"), buf, 260):
            assert mcp._vault_forbidden(Path(buf.value) / "k.md", vault)
    for line in ("?? ozel./x.md", "?? ozel /x.md", " M ozel/a.md", "?? .depolar/q", "?? ozel:ads"):
        assert mcp._secret_line(line), line
    assert not mcp._secret_line("?? kod/main.py")


# --- 3: history.* salt-okuma süzgeci ---

def test_salt_okuma_history_yanitlari_suzulur_ve_hatada_bos():
    hub = ControlHub(TOKEN, {HOST}, "0.1.0")
    hub.hidden_terminals = lambda: set()
    hub.hidden_sessions = lambda: {"gizli"}
    s = hub.redact_result("history.search", {"hits": [{"session_id": "gizli"}, {"session_id": "a"}], "more": False})
    assert s["hits"] == [{"session_id": "a"}]
    s = hub.redact_result("history.sessions", {"sessions": [{"id": "gizli"}, {"id": "a"}], "more": False})
    assert s["sessions"] == [{"id": "a"}]
    d = hub.redact_result("history.session", {"session": {"id": "gizli", "title": "T", "account": "a1"},
                                              "turns": [{"prompt": "x"}]})
    assert d == {"session": None, "turns": []}  # üst veri (id, hesap) de gitmez
    ok = {"session": {"id": "a", "title": "T"}, "turns": [{"prompt": "x"}]}
    assert hub.redact_result("history.session", ok) == ok

    def boom():
        raise RuntimeError

    hub.hidden_sessions = boom  # süzgeç hatası: fail-closed
    assert hub.redact_result("history.search", {"hits": [{"session_id": "a"}], "more": False})["hits"] == []
    assert hub.redact_result("history.sessions", {"sessions": [{"id": "a"}], "more": False})["sessions"] == []
    assert hub.redact_result("history.session", ok)["turns"] == []


# --- 6: accounts göreli yol / kırık junction ---

def test_junction_goreli_src_mutlak_olur_ve_kirik_junction_var_sayilir(tmp_path, monkeypatch):
    from masa_daemon import accounts

    src = tmp_path / "kaynak"
    src.mkdir()
    (src / "a.txt").write_text("x", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    dst = tmp_path / "bag"
    assert accounts._link_dir(Path("kaynak"), dst) == "junction"
    assert (dst / "a.txt").read_text(encoding="utf-8") == "x"
    # kırık junction: hedef silindi; is_junction() doğru, exists() yanlış
    import shutil
    shutil.rmtree(src)
    assert dst.is_junction() and not dst.exists()


@pytest.mark.skipif(os.name != "nt", reason="junction yalnız Windows")
def test_add_account_kirik_junction_hedefi_hata_vermez_exists_der(tmp_path):
    import _winapi
    import shutil
    from masa_daemon import accounts

    dst_dir = tmp_path / "hedef"
    dst_dir.mkdir()
    gone = tmp_path / "silinecek"
    gone.mkdir()
    name = accounts.SHARED_DIRS[0]
    _winapi.CreateJunction(str(gone), str(dst_dir / name))
    shutil.rmtree(gone)  # kırık junction: is_junction() doğru, exists() yanlış
    assert (dst_dir / name).is_junction() and not (dst_dir / name).exists()
    src = tmp_path / "kaynak"
    (src / name).mkdir(parents=True)
    res = accounts.add_account("claude", "kirik", source=src, target=dst_dir)  # FileExistsError fırlatmamalı
    assert any(a.name == name and a.status == "exists" for a in res.actions)


# --- tur 2 denetim: kırmızı->yeşil ---

def test_cards_girintili_kapanis_ve_devam_satiri_gizli():
    from masa_daemon.vault.cards import is_visible

    vektor = "---\nsensitivity: E2\nnot: |\n  ---\nsensitivity: E4\n---\ngizli"
    assert not is_visible(vektor)
    assert _mcp()._is_e4(vektor)
    assert not is_visible("---\nsensitivity: E2\n  - E4\n---\n")
    assert not is_visible("---\nsensitivity: E2\n  devam\n---\n")
    assert is_visible("---\nsensitivity: E2\nid: a\n---\nx")
    assert is_visible("---\nsensitivity: E2   \n---\nx")


def test_mcp_proje_karti_id_alt_klasor_okunamaz_ve_yok_fail_closed(tmp_path, monkeypatch):
    mcp = _mcp()
    vault = tmp_path / "v"
    for d in ("Kisisel Finans", "alt/Gizli", "Acik"):
        (vault / "projeler" / d).mkdir(parents=True)
    (vault / "projeler" / "Kisisel Finans" / "Kisisel Finans.md").write_text(
        "---\nid: finans\nsensitivity: E4\n---\n", "utf-8")
    (vault / "projeler" / "alt" / "Gizli" / "Gizli.md").write_text("---\nid: g1\nsensitivity: E4\n---\n", "utf-8")
    (vault / "projeler" / "Acik" / "Acik.md").write_text("---\nid: acik\nsensitivity: E2\n---\n", "utf-8")
    assert mcp._project_card_e4(vault, "finans")  # history.project id taşır, ad değil
    assert mcp._project_card_e4(vault, "Kisisel Finans")
    assert mcp._project_card_e4(vault, "Gizli")  # alt klasör
    assert mcp._project_card_e4(vault, "g1")
    assert not mcp._project_card_e4(vault, "Acik") and not mcp._project_card_e4(vault, "acik")
    assert mcp._project_card_e4(vault, "yok-boyle-proje")  # bulunamadı = gizli
    assert mcp._project_card_e4(tmp_path / "bos-vault", "Acik")  # projeler/ yok = gizli

    def boom(*a, **k):
        raise PermissionError

    monkeypatch.setattr(mcp, "_read_head", boom)
    assert mcp._project_card_e4(vault, "Acik")  # okunamıyor = gizli


def test_mcp_git_satir_suzgeci_nfd_ve_noktalama():
    mcp = _mcp()
    for line in ("?? o\u0308zel/gizli.md", "abc1234 ingest: (ozel/saglik.md) guncellendi", "abc1234 lint: [ozel] duzen",
                 "abc1234 duzen: `ozel/aile.md`", "abc1234 fix(ozel): not", "abc1234 karar: ozel, para",
                 "abc1234 x ÖZEL/y", "abc1234 .depolar,x"):
        assert mcp._secret_line(line), line
    for line in ("?? kod/main.py", "abc1234 duzeltme listesi"):
        assert not mcp._secret_line(line), line


def test_mcp_unc_ve_uzun_yol_oneki_fail_closed(tmp_path):
    mcp = _mcp()
    vault = mcp._real(tmp_path / "v")
    assert mcp._vault_forbidden(Path(r"\\?\C:\x\ozel\k.md"), vault)
    assert mcp._vault_forbidden(Path(r"\\localhost\C$\x\ozel\k.md"), vault)


def test_salt_okuma_history_buyuk_kucuk_harf_atlatmasi():
    hub = ControlHub(TOKEN, {HOST}, "0.1.0")
    hub.hidden_terminals = lambda: set()
    hub.hidden_sessions = lambda: {"ABC-123"}
    r = hub.redact_result("history.search", {"hits": [{"session_id": "abc-123"}, {"session_id": "x"}], "more": False})
    assert r["hits"] == [{"session_id": "x"}]
    assert hub.redact_result("history.session", {"session": {"id": "abc-123"}, "turns": [1]}) == {
        "session": None, "turns": []}
    assert hub._is_secret({"session_id": "abc-123"}, set(), {"ABC-123"})


def test_link_dir_kaynak_yoksa_asili_junction_birakmaz(tmp_path):
    from masa_daemon import accounts

    dst = tmp_path / "bag"
    with pytest.raises(FileNotFoundError):
        accounts._link_dir(tmp_path / "yok_kaynak", dst)
    assert not os.path.lexists(dst) and not dst.is_junction()


def test_git_submit_kapanista_giterror_verir():
    git_status.shutdown_executor()
    try:
        with pytest.raises(git_status.GitError):
            git_status._submit(lambda: 1)
    finally:
        git_status.open_executor()
    git_status._executor().shutdown(wait=False)  # kapanışla yarış: submit RuntimeError atar -> GitError
    try:
        with pytest.raises(git_status.GitError):
            git_status._submit(lambda: 1)
    finally:
        git_status.shutdown_executor()
        git_status.open_executor()


def test_dropped_quiet_yalniz_quiet_yazimlari_sayar(tmp_path):
    db = Database(tmp_path / "masa.db", ROOT / "migrations", tmp_path / "bk")
    db.safe_mode = "test"  # güvenli kip: hatalar yutulur
    db._exec("SELECT * FROM yok_tablo")
    assert db.dropped_quiet == 0
    db._exec("SELECT * FROM yok_tablo", quiet=True)
    assert db.dropped_quiet == 1


# --- tur 3 denetim: canlı PoC tablosu (izin listesi tasarımı) ---

_POC_GIZLI = [
    "---\nsensitivity: E2\nnot: \"a\x0c---\x0c\"\nsensitivity: E4\n---\ngizli",  # FF ile sahte kapanış
    "---\nsensitivity: E2\nnot: \"a\x0b---\x0b\"\nsensitivity: E4\n---\n",
    "---\nsensitivity: E2\nnot: \"a\r---\r\"\nsensitivity: E4\n---\n",
    "---\nsensitivity: E2\nnot: \"a\x85---\x85\"\nsensitivity: E4\n---\n",
    "---\nsensitivity: E2\nnot: \"a\u2028---\u2028\"\nsensitivity: E4\n---\n",
    "---\nsensitivity: E2\nnot: \"a\u2029---\u2029\"\nsensitivity: E4\n---\n",
    "---\nsensitivity: E2\n\n  E4\n---\ngizli",  # boş satırdan sonra devam
    "---\nsensitivity: E2\n# yorum\n  - E4\n---\ngizli",
    "---\nsensitivity: E2#E4\n---\n",
    "---\nsensitivity: \"E2\"#E4\n---\n",
    "---\nsensitivity: E2\n\"sensitivit\x79\": E4\n---\n",  # kaçışlı anahtar
    "---\nsensitivity: E2\n? sensitivity\n: E4\n---\n",  # açık anahtar
    "\t---\nsensitivity: E2\n---\n",  # girintili açılış
    "---\nsensitivity: E2\nliste:\n  - \"\\x45\\x34\"\n---\n",  # liste öğesinde hex kaçışı
    "---\nsensitivity: E2\ntags: [\"\\x45\\x34\"]\n---\n",  # akış listesinde hex kaçışı
    "---\nsensitivity: E2\nsensİtivity: E4\n---\n",  # Türkçe İ ile ikinci anahtar
]
_POC_GORUNUR_DEGIL_E4 = [
    "---\nsensitivity: E2\u200b\n---\n", "---\nsensitivity: E2\u200f\n---\n", "---\nsensitivity: E\u200b4\n---\n",
    "---\nsensitivity: E4\n---\n", "---\nSensitivity: E2\n---\n",
]


def test_poc_tablosu_cards_ve_mcp_ayni_karar():
    from masa_daemon.vault.cards import is_visible

    mcp = _mcp()
    for t in _POC_GIZLI + _POC_GORUNUR_DEGIL_E4:
        assert not is_visible(t), repr(t)
        assert mcp._is_e4(t), repr(t)
    # '...' kapanış değildir: gizli (Bulgu 3)
    assert not is_visible("---\nsensitivity: E2\n...\n")
    assert mcp._is_e4("---\nsensitivity: E2\n...\n")
    assert mcp._is_e4("---\nsensitivity: E2\n") and not mcp._is_e4("---\nsensitivity: E2\n---\n")
    assert not is_visible("---\nsensitivity: E2\n" + "a: b\n" * 20_000 + "---\n")  # frontmatter boyut sınırı
    assert not is_visible("---\nsensitivity: E2\n" + "\n" * 70_000 + "---\n")  # boş satırlarla boyut sınırı


def test_gercek_vault_bicimli_kartlar_gorunur_kalir():
    from masa_daemon.vault.cards import is_visible

    kart = ("---\ntype: proje\ntags: [sistem, ajan]\ndurum: aktif\nklasör: C:\\Users\\kullanici\\code\\proje\n"
            "faz: \"M1 \\\"deneme\\\" sürüyor\"\nsonraki_eylem: 'Önce A sonra B'\nstatus: canonical\n"
            "sensitivity: E2\nallow_external_ai: false\nid: projeler-x\nguncelleme: 2026-11-17 # not\n"
            "skill_profilleri:\n  - web\n  - yazilim\n---\n# Kart\ngövde: serbest ```yaml\nsensitivity: E4\n```\n")
    assert is_visible(kart) and is_visible("\ufeff" + kart) and is_visible(kart.replace("\n", "\r\n"))
    assert not is_visible(kart.replace("sensitivity: E2", "sensitivity: E2\nsensitivity: E3"))


def test_mcp_proje_karti_tur3_atlatmalari(tmp_path):
    mcp = _mcp()
    vault = tmp_path / "v"
    pr = vault / "projeler"
    (pr / "Masa").mkdir(parents=True)
    (pr / "Masa" / "Masa.md").write_text("---\nid: masa\nsensitivity: E2\n---\n", "utf-8")
    # 2.1 gövdede örnek id: satırı meşru projeyi gizlememeli
    (pr / "Masa" / "ornek.md").write_text("# not\n```yaml\nid: masa\n```\n", "utf-8")
    # 2.2 ilgisiz okunamayan dosya tüm projeleri gizlememeli
    (pr / "Baska.md").write_text("---\nid: baska\nsensitivity: E2\n---\n", "utf-8")
    orijinal = mcp._read_head

    def secici(path, limit):
        if Path(path).name == "Baska.md":
            raise PermissionError
        return orijinal(path, limit)

    mcp._read_head = secici
    try:
        assert not mcp._project_card_e4(vault, "Masa") and not mcp._project_card_e4(vault, "masa")
    finally:
        mcp._read_head = orijinal
    # 3.1 İ/i katlama
    (pr / "G1").mkdir()
    (pr / "G1" / "G1.md").write_text("---\nid: İleri\nsensitivity: E4\n---\n", "utf-8")
    (pr / "V1.md").write_text("---\nid: ileri\nsensitivity: E2\n---\n", "utf-8")
    assert mcp._project_card_e4(vault, "ileri")
    # 3.2 çift id satırı: ilk id farklı, ikincisi eşleşir
    (pr / "G2.md").write_text("---\nid: baska2\nid: finans\nsensitivity: E4\n---\n", "utf-8")
    (pr / "Finans.md").write_text("---\nid: finans\nsensitivity: E2\n---\n", "utf-8")
    assert mcp._project_card_e4(vault, "finans")
    # 3.3 ortak id: ad görünür, id gizli kartla ortak
    (pr / "AcikAd.md").write_text("---\nid: ortak_id\nsensitivity: E2\n---\n", "utf-8")
    (pr / "GizliAd.md").write_text("---\nid: ortak_id\nsensitivity: E4\n---\n", "utf-8")
    assert mcp._proj_hidden(vault, {"id": "ortak_id", "name": "AcikAd"})
    # 2.4 alt klasördeki kartın devir notu bulunur
    (pr / "alt" / "P1").mkdir(parents=True)
    (pr / "alt" / "P1" / "P1.md").write_text("---\nid: p1\nsensitivity: E2\n---\n", "utf-8")
    (pr / "alt" / "P1" / "P1 - devir.md").write_text("---\nsensitivity: E2\n---\n## Aktif Hedef\nhedef\n", "utf-8")
    mcp.daemon_call = lambda cmd, data=None: {"vault_root": str(vault), "code_root": str(tmp_path),
                                              "projects": [{"id": "p1", "name": "P1"}]}
    assert "hedef" in mcp.tool_devir({"proje": "p1"})


def test_secret_line_cf_alt_cizgi_ve_ekler():
    mcp = _mcp()
    for line in ("?? o\u200bzel/saglik.md", "?? o\u200fzel/saglik.md", "?? o\u202ezel/saglik.md",
                 "?? o\u00adzel/saglik.md", "abc1234 .depo\u200blar/x", "?? ozel_yedek/saglik.md",
                 "?? .depolar_yedek/x.md", "abc1234 ozelden tasindi", "abc1234 ozelde degisiklik",
                 "abc1234 özelden alındı", "?? ozel2/x.md", "?? DEPOLA~1/x.md", "?? OZEL~1/x"):
        assert mcp._secret_line(line), line


def test_set_hidden_window_kilit_hatasinda_3_kez_dener(tmp_path, monkeypatch):
    import sqlite3

    db = Database(tmp_path / "masa.db", ROOT / "migrations", tmp_path / "bk")
    real = db._exec
    calls = []

    def flaky(sql, args=(), **kw):
        if "hidden_windows" in sql:
            calls.append(1)
            if len(calls) < 3:
                raise sqlite3.OperationalError("database is locked")
        return real(sql, args, **kw)

    monkeypatch.setattr(db, "_exec", flaky)
    db.set_hidden_window("t1", "C:\\x", 1.0, 2.0)
    assert len(calls) == 3
    db.close()


def test_mcp_frontmatter_ids_girintili_ayrac_64kb_ve_devir_kapanis(tmp_path):
    from masa_daemon.vault.cards import is_visible

    mcp = _mcp()
    vault = tmp_path / "v"
    pr = vault / "projeler"
    (pr / "Ortak").mkdir(parents=True)
    # 1. Blok skaler içinde girintili '  ---' barındıran E4 kartında sonraki id: ortak atlanmamalı
    (pr / "Ortak" / "GizliOrtak.md").write_text(
        "---\nnot: |\n  ---\nid: ortak\nsensitivity: E4\n---\n", "utf-8")
    (pr / "Ortak" / "Ortak.md").write_text("---\nid: ortak\nsensitivity: E2\n---\n", "utf-8")
    assert "ortak" in mcp._frontmatter_ids("---\nnot: |\n  ---\nid: ortak\nsensitivity: E4\n---\n")
    assert mcp._card_state(vault, "ortak") == "hidden"
    assert mcp._project_card_e4(vault, "ortak") is True

    # 2. 16-64 KB arası (25.9 KB) meşru E2 kartı hem daemon'da hem MCP'de görünür
    dolgu = "\n".join(f"alan_{i}: {'x' * 80}" for i in range(280))  # ~25.5 KB
    buyuk_e2 = f"---\ntype: proje\n{dolgu}\nid: buyuk\nsensitivity: E2\n---\n# Buyuk\n"
    assert 20_000 < len(buyuk_e2) < 60_000
    (pr / "Buyuk").mkdir()
    (pr / "Buyuk" / "Buyuk.md").write_text(buyuk_e2, "utf-8")
    assert is_visible(buyuk_e2) is True
    assert mcp._project_card_e4(vault, "Buyuk") is False
    assert mcp._project_card_e4(vault, "buyuk") is False

    # 3. 16 KB sonrasında id: hedef taşıyan E4 kartı görünür Hedef.md ile çakıştığında gizli kalmalı
    (pr / "Hedef").mkdir()
    (pr / "Hedef" / "Hedef.md").write_text("---\nid: hedef\nsensitivity: E2\n---\n", "utf-8")
    (pr / "Hedef" / "Tuzak.md").write_text(f"---\n{dolgu}\nid: hedef\nsensitivity: E4\n---\n", "utf-8")
    assert mcp._project_card_e4(vault, "hedef") is True

    # 4. Tam '---' kapanışında devir_summary frontmatter'ı gövdeye katmaz; '...' ve '--- ' gizlidir
    ozet = mcp.devir_summary("---\nsensitivity: E2\nid: d1\n---\n## Aktif Hedef\ntemiz hedef\n")
    assert "temiz hedef" in ozet and "sensitivity" not in ozet and "d1" not in ozet
    for fence in ("...", "... ", "--- "):
        assert mcp._is_e4(f"---\nsensitivity: E2\nid: d1\n{fence}\n## Aktif Hedef\nx\n")

    # 5. Alt klasördeki proje adında '[' / ']' varsa tool_devir glob hatası yapmadan bulur
    (pr / "alt" / "Proje [1]").mkdir(parents=True)
    (pr / "alt" / "Proje [1]" / "Proje [1].md").write_text("---\nid: p_koseli\nsensitivity: E2\n---\n", "utf-8")
    (pr / "alt" / "Proje [1]" / "Proje [1] - devir.md").write_text(
        "---\nsensitivity: E2\n---\n## Aktif Hedef\nkoseli hedef\n", "utf-8")
    mcp.daemon_call = lambda cmd, data=None: {
        "vault_root": str(vault), "code_root": str(tmp_path),
        "projects": [{"id": "p_koseli", "name": "Proje [1]"}],
    }
    assert "koseli hedef" in mcp.tool_devir({"proje": "p_koseli"})


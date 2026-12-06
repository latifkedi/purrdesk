"""P30: önerili yazma (Ö12) + gizli oturum (K21). Testler yalnız geçici klasördeki sahte vault'a yazar."""

import json
import os
import subprocess
import threading
import time
import unicodedata
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from starlette.testclient import TestClient

from masa_daemon import config
from masa_daemon import protocol as p
from masa_daemon.app import create_app
from masa_daemon.db.store import Database
from masa_daemon.history.ingest import Indexer, Root
from masa_daemon.history.service import HistoryStore
from masa_daemon.restore import LayoutKeeper
from masa_daemon.vault import edits
from masa_daemon.vault.pano import parse_pano
from masa_daemon.vault.writer import (
    MAX_BYTES, TMP_SUFFIX, VaultWriter, WriteRefused, check_path, read_doc, sha256)

MIGRATIONS = Path(__file__).resolve().parents[2] / "migrations"
FM = "---\ntype: proje\nid: {id}\nsensitivity: E2\n---\n"
DEVIR_FM = "---\ntype: devir\nsensitivity: E2\n---\n"
OLD = "2026-11-17 01:00 · claude · eski iş"
NEW = "2026-11-17 11:30 · codex · yeni iş"
NOW = datetime(2026, 11, 17, 12, 0)


def card_text(pid: str, workers: list[str]) -> str:
    return FM.format(id=pid) + "# Kart\n\n## Şu an çalışan\n" + "".join(f"- {w}\n" for w in workers) + "\n## Notlar\nx\n"


PANO = (DEVIR_FM + "# Yönetim - devir\n\n## Açık görevler\n"
        "| Tarih | Proje | Görev | Yol | Model | Durum | Sonuç |\n|---|---|---|---|---|---|---|\n"
        "| {NOW} | Alfa | P30 yazıcı | w/p30 | opus | çalışıyor | |\n"
        "| 2026-11-17 09:00 | Alfa | eski | w | sonnet | bitti | ok |\n"
        "| {NOW} | Alfa | P30 yazıcı | w/p30 | opus | çalışıyor | ikinci |\n"
        "\n## Biten görevler\n").replace("{NOW}", datetime.now().strftime("%Y-%m-%d %H:%M"))  # sabit tarih 24 saat sonra bayat olurdu
DEVIR = DEVIR_FM + "# Alfa - devir\n\n- **Son Yapılan Adım:** a\n- **Sıradaki Adım:** eski adım\n- **Açık Soru:** yok\n"


@pytest.fixture
def vault(tmp_path: Path) -> Path:
    v = tmp_path / "vault"
    (v / "projeler" / "Alfa").mkdir(parents=True)
    (v / "projeler" / "Yönetim").mkdir(parents=True)
    (v / "ozel").mkdir()
    (v / "projeler" / "Alfa" / "Alfa.md").write_text(card_text("projeler-alfa", [OLD, NEW]), "utf-8")
    (v / "projeler" / "Alfa" / "Alfa - devir.md").write_text(DEVIR, "utf-8")
    (v / "projeler" / "Yönetim" / "Yönetim - devir.md").write_text(PANO, "utf-8")
    (v / "ozel" / "gizli.md").write_text("gizli", "utf-8")
    return v


def W(vault: Path, **kw) -> VaultWriter:
    return VaultWriter(vault, vault.parent / "locks", **kw)


CARD = "projeler/Alfa/Alfa.md"
DEV = "projeler/Alfa/Alfa - devir.md"
PANO_REL = "projeler/Yönetim/Yönetim - devir.md"


def _mklink(link: Path, target: Path) -> None:
    subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], check=True, capture_output=True)


# --- kapalı liste ---

def test_kapali_liste_izinli_yollar(vault):
    assert check_path(vault, CARD).name == "Alfa.md"
    assert check_path(vault, DEV.replace("/", "\\")).name == "Alfa - devir.md"
    assert check_path(vault, PANO_REL).name == "Yönetim - devir.md"


@pytest.mark.parametrize("rel", [
    "ozel/gizli.md", "projeler/ozel/ozel.md", "projeler/OZEL/OZEL.md", "projeler/.depolar/.depolar.md",
    "projeler/Alfa/Alfa - kararlar.md", "projeler/Alfa/Beta.md", "projeler/Alfa/alt/Alfa.md", "inbox.md",
    "../vault/projeler/Alfa/Alfa.md", "projeler/../ozel/gizli.md", "projeler/Alfa/../Alfa/Alfa.md",
    "C:/Windows/win.ini", "C:projeler/Alfa/Alfa.md", "\\\\sunucu\\pay\\projeler\\Alfa\\Alfa.md",
    "\\\\?\\C:\\projeler\\Alfa\\Alfa.md", "//?/C:/x", "/projeler/Alfa/Alfa.md",
    "projeler/Alfa/Alfa.md:akis", "projeler/Alfa/Alfa.md::$DATA", "projeler/ALFA~1/Alfa.md",
    "projeler/Alfa./Alfa..md", "projeler/Alfa /Alfa .md", "PROJELER/Alfa/Alfa.md", "projeler/Alfa/ALFA.md",
    "", "projeler/Alfa/Alfa.md\x00", "x" * 500,
])
def test_kapali_liste_disi_reddedilir(vault, rel):
    with pytest.raises(WriteRefused) as e:
        check_path(vault, rel)
    assert e.value.code in ("forbidden", "not_found")
    assert (vault / "ozel" / "gizli.md").read_text("utf-8") == "gizli"


def test_junction_ile_ozel_e_kacis_reddedilir(vault):
    (vault / "ozel" / "Gizli").mkdir()
    (vault / "ozel" / "Gizli" / "Gizli.md").write_text(card_text("x", []), "utf-8")
    _mklink(vault / "projeler" / "Gizli", vault / "ozel" / "Gizli")
    with pytest.raises(WriteRefused) as e:
        check_path(vault, "projeler/Gizli/Gizli.md")
    assert e.value.code == "forbidden"


def test_vault_disina_junction_reddedilir(vault, tmp_path):
    out = tmp_path / "dis" / "Dis"
    out.mkdir(parents=True)
    (out / "Dis.md").write_text(card_text("dis", []), "utf-8")
    _mklink(vault / "projeler" / "Dis", out)
    with pytest.raises(WriteRefused):
        check_path(vault, "projeler/Dis/Dis.md")


def test_projeler_klasoru_junction_ise_reddedilir(tmp_path):
    real = tmp_path / "gercek"
    (real / "Alfa").mkdir(parents=True)
    (real / "Alfa" / "Alfa.md").write_text(card_text("a", [OLD]), "utf-8")
    v = tmp_path / "v"
    v.mkdir()
    _mklink(v / "projeler", real)
    with pytest.raises(WriteRefused):
        check_path(v, CARD)


def test_sabit_bag_reddedilir(vault):
    (vault / "projeler" / "Beta").mkdir()
    os.link(vault / "ozel" / "gizli.md", vault / "projeler" / "Beta" / "Beta.md")
    with pytest.raises(WriteRefused) as e:
        check_path(vault, "projeler/Beta/Beta.md")
    assert e.value.code == "forbidden"


def test_e4_not_yazilmaz(vault):
    path = vault / "projeler" / "Alfa" / "Alfa.md"
    path.write_text(card_text("projeler-alfa", [OLD]).replace("E2", "E4"), "utf-8")
    with pytest.raises(WriteRefused) as e:
        W(vault).propose(CARD, edits.remove_worker(OLD, NOW))
    assert e.value.code == "forbidden"


def test_nfd_klasor_adi(tmp_path):
    name = unicodedata.normalize("NFD", "Görüş")
    v = tmp_path / "v"
    (v / "projeler" / name).mkdir(parents=True)
    (v / "projeler" / name / f"{name}.md").write_text(card_text("g", [OLD]), "utf-8")
    rel = f"projeler/{name}/{name}.md"
    w = W(v)
    prop = w.propose(rel, edits.remove_worker(OLD, NOW))
    assert w.apply(rel, edits.remove_worker(OLD, NOW), prop.sha, "test", "t").status == "written"
    # NFC ile istenen yol diskte yok (NTFS ad normalleştirmez): bulunamadı, başka dosyaya yazılmaz
    with pytest.raises(WriteRefused) as e:
        check_path(v, unicodedata.normalize("NFC", rel))
    assert e.value.code == "not_found"


# --- çakışma, atomiklik, kilit ---

def test_cakisma_yazmaz_ve_guncel_farki_doner(vault):
    w = W(vault)
    fn = edits.remove_worker(OLD, NOW)
    prop = w.propose(CARD, fn)
    path = vault / CARD
    path.write_text(path.read_text("utf-8").replace("## Notlar", "## Notlar\nAda ekledi"), "utf-8")
    before = path.read_bytes()
    out = w.apply(CARD, fn, prop.sha, "test", "t")
    assert out.status == "conflict" and out.proposal is not None
    assert path.read_bytes() == before
    assert out.proposal.sha == sha256(before) and any(op == "del" for op, _ in out.proposal.diff)
    assert w.apply(CARD, fn, out.proposal.sha, "test", "t").status == "written"
    assert OLD not in path.read_text("utf-8") and "Ada ekledi" in path.read_text("utf-8")


def test_cakismada_satir_artik_yoksa_mesaj(vault):
    w = W(vault)
    fn = edits.remove_worker(OLD, NOW)
    prop = w.propose(CARD, fn)
    path = vault / CARD
    path.write_text(card_text("projeler-alfa", [NEW]), "utf-8")
    out = w.apply(CARD, fn, prop.sha, "test", "t")
    assert out.status == "conflict" and out.proposal is None and "bulunamadı" in out.message


def test_yazim_aninda_araya_giren_degisiklik_ezilmez(vault):
    w = W(vault)
    fn = edits.remove_worker(OLD, NOW)
    prop = w.propose(CARD, fn)
    path = vault / CARD
    w.before_replace = lambda: path.write_text(path.read_text("utf-8") + "\nObsidian\n", "utf-8")
    out = w.apply(CARD, fn, prop.sha, "test", "t")
    assert out.status == "conflict"
    assert path.read_text("utf-8").endswith("Obsidian\n") and OLD in path.read_text("utf-8")
    assert not list(path.parent.glob(f"*{TMP_SUFFIX}"))


def test_guc_kesilmesi_yarim_dosya_birakmaz(vault):
    w = W(vault)
    fn = edits.remove_worker(OLD, NOW)
    path = vault / CARD
    before = path.read_bytes()

    def crash() -> None:
        raise KeyboardInterrupt  # replace'ten hemen önce süreç ölüyor

    w.before_replace = crash
    with pytest.raises(KeyboardInterrupt):
        w.apply(CARD, fn, sha256(before), "test", "t")
    assert path.read_bytes() == before
    assert not list(path.parent.glob(f"*{TMP_SUFFIX}"))


def test_cokusten_kalan_gecici_dosya_temizlenir(vault):
    path = vault / CARD
    stale = path.parent / f".Alfa.md.abc{TMP_SUFFIX}"
    stale.write_bytes(b"yarim")
    old = time.time() - 3600
    os.utime(stale, (old, old))
    fresh = path.parent / f".Alfa.md.xyz{TMP_SUFFIX}"
    fresh.write_bytes(b"baska yazici")
    w = W(vault)
    fn = edits.remove_worker(OLD, NOW)
    assert w.apply(CARD, fn, sha256(path.read_bytes()), "t", "t").status == "written"
    assert not stale.exists() and fresh.exists()


def test_eszamanli_iki_yazma_yalniz_biri_yazar(vault):
    path = vault / DEV
    base = sha256(path.read_bytes())
    results: list[str] = []
    barrier = threading.Barrier(8)

    def run(i: int) -> None:
        w = W(vault)
        barrier.wait()
        results.append(w.apply(DEV, edits.set_next_step(f"adım {i}"), base, "t", "t").status)

    threads = [threading.Thread(target=run, args=(i,)) for i in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert results.count("written") == 1 and results.count("conflict") == 7
    assert path.read_text("utf-8").count("**Sıradaki Adım:** adım ") == 1


def test_degisiklik_yoksa_yazmaz(vault):
    w = W(vault)
    path = vault / DEV
    fn = edits.set_next_step("eski adım")
    mtime = path.stat().st_mtime_ns
    assert w.apply(DEV, fn, sha256(path.read_bytes()), "t", "t").status == "unchanged"
    assert path.stat().st_mtime_ns == mtime


# --- kodlama, satır sonu, boyut ---

def test_crlf_bom_ve_karisik_satir_sonu_korunur(vault):
    path = vault / CARD
    raw = ("\ufeff" + card_text("projeler-alfa", [OLD, NEW])).replace("\n", "\r\n").encode("utf-8")
    raw = raw.replace(b"## Notlar\r\n", b"## Notlar\n")  # karışık
    path.write_bytes(raw)
    w = W(vault)
    fn = edits.remove_worker(OLD, NOW)
    assert w.apply(CARD, fn, sha256(raw), "t", "t").status == "written"
    out = path.read_bytes()
    assert out.startswith(b"\xef\xbb\xbf") and b"## Notlar\nx\r\n" in out
    assert out == raw.replace(f"- {OLD}\r\n".encode(), b"")


def test_utf8_olmayan_dosya_bozulmaz(vault):
    path = vault / DEV
    path.write_bytes(DEVIR.encode("cp1254"))
    with pytest.raises(WriteRefused) as e:
        W(vault).propose(DEV, edits.set_next_step("x"))
    assert e.value.code == "encoding"


def test_cok_buyuk_dosya(vault):
    path = vault / DEV
    path.write_text(DEVIR + "x" * (MAX_BYTES + 10), "utf-8")
    with pytest.raises(WriteRefused) as e:
        W(vault).propose(DEV, edits.set_next_step("x"))
    assert e.value.code == "too_large"


def test_buyuk_dosyada_fark_kisa(vault):
    path = vault / DEV
    path.write_text(DEVIR + "".join(f"satır {i}\n" for i in range(50_000)), "utf-8")
    prop = W(vault).propose(DEV, edits.set_next_step("yeni"))
    assert len(prop.diff) < 10 and ("add", "- **Sıradaki Adım:** yeni") in prop.diff


# --- üç kullanım ---

def test_bayat_satir_silinir_yeni_satir_silinmez(vault):
    w = W(vault)
    prop = w.propose(CARD, edits.remove_worker(OLD, NOW))
    assert ("del", f"- {OLD}") in prop.diff
    with pytest.raises(WriteRefused) as e:
        w.propose(CARD, edits.remove_worker(NEW, NOW))
    assert "bayat değil" in e.value.message


def test_calisan_bolumu_yok_ya_da_cift(vault):
    path = vault / CARD
    path.write_text(FM.format(id="a") + "# Kart\n", "utf-8")
    with pytest.raises(WriteRefused) as e:
        W(vault).propose(CARD, edits.remove_worker(OLD, NOW))
    assert e.value.code == "not_found"
    path.write_text(card_text("a", [OLD]) + "\n## Şu an çalışan\n- " + OLD + "\n", "utf-8")
    with pytest.raises(WriteRefused) as e:
        W(vault).propose(CARD, edits.remove_worker(OLD, NOW))
    assert "birden çok" in e.value.message


def test_satir_bulunamadi_ve_yorum_satiri_silinmez(vault):
    path = vault / CARD
    path.write_text(card_text("a", []).replace("## Şu an çalışan\n", f"## Şu an çalışan\n<!-- {OLD} -->\n"), "utf-8")
    with pytest.raises(WriteRefused) as e:
        W(vault).propose(CARD, edits.remove_worker(OLD, NOW))
    assert e.value.code == "not_found"


def test_baska_bolumdeki_ayni_satir_dokunulmaz(vault):
    path = vault / CARD
    path.write_text(card_text("a", [OLD]) + f"\n## Arşiv\n- {OLD}\n", "utf-8")
    w = W(vault)
    w.apply(CARD, edits.remove_worker(OLD, NOW), sha256(path.read_bytes()), "t", "t")
    assert path.read_text("utf-8").count(OLD) == 1 and path.read_text("utf-8").endswith(f"## Arşiv\n- {OLD}\n")


def test_pano_durum_degisir_kimlik_okuyucuyla_ayni(vault):
    path = vault / PANO_REL
    tasks = parse_pano(path.read_text("utf-8"))
    assert [t for _, t in edits.task_ids(path.read_text("utf-8"))] == [t.id for t in tasks]
    second = tasks[1]  # aynı satırın ikinci kopyası (kimlik -2)
    w = W(vault)
    w.apply(PANO_REL, edits.set_task_status(second.id, "test | bekliyor"), sha256(path.read_bytes()), "t", "t")
    text = path.read_text("utf-8")
    assert "| opus | test \\| bekliyor | ikinci |" in text and "| opus | çalışıyor | |" in text
    after = parse_pano(text)
    assert after[1].status == "test | bekliyor" and after[0].status == "çalışıyor"


def test_pano_kapali_satir_ve_bilinmeyen_kimlik(vault):
    with pytest.raises(WriteRefused) as e:
        W(vault).propose(PANO_REL, edits.set_task_status("yok", "bitti"))
    assert e.value.code == "not_found"
    with pytest.raises(WriteRefused):
        edits.set_task_status("x", "   \n ")


def test_pano_baglanti_ve_kacisli_hucre(vault):
    path = vault / PANO_REL
    path.write_text(PANO.replace("| Alfa | P30 yazıcı | w/p30 |", "| [[Alfa|a]] | P\\|30 | w |", 1), "utf-8")
    t = parse_pano(path.read_text("utf-8"))[0]
    W(vault).apply(PANO_REL, edits.set_task_status(t.id, "hata"), sha256(path.read_bytes()), "t", "t")
    assert "| [[Alfa|a]] | P\\|30 | w | opus | hata | |" in path.read_text("utf-8")


def test_siradaki_adim_duzenlenir(vault):
    path = vault / DEV
    W(vault).apply(DEV, edits.set_next_step("çok\nsatırlı   değer"), sha256(path.read_bytes()), "t", "t")
    text = path.read_text("utf-8")
    assert "- **Sıradaki Adım:** çok satırlı değer\n" in text and "- **Açık Soru:** yok" in text


def test_siradaki_adim_yok_ve_frontmatter_atlanir(vault):
    path = vault / DEV
    path.write_text("---\ntype: devir\nsensitivity: E2\nnot: \"- **Sıradaki Adım:** fm\"\n---\n# x\n", "utf-8")
    with pytest.raises(WriteRefused) as e:
        W(vault).propose(DEV, edits.set_next_step("x"))
    assert e.value.code == "not_found"


def test_siradaki_adim_bos_deger_ve_degersiz_satir(vault):
    with pytest.raises(WriteRefused):
        edits.set_next_step("  ")
    path = vault / DEV
    path.write_text(DEVIR.replace("- **Sıradaki Adım:** eski adım", "- **Sıradaki Adım (Hemen):**"), "utf-8")
    W(vault).apply(DEV, edits.set_next_step("yeni"), sha256(path.read_bytes()), "t", "t")
    assert "- **Sıradaki Adım (Hemen):** yeni\n" in path.read_text("utf-8")


# --- denetim izi ve daemon komutları ---

def test_denetim_izi(vault, tmp_path):
    db = Database(tmp_path / "masa.db", MIGRATIONS)
    w = W(vault, audit=db.add_vault_write)
    path = vault / DEV
    before = sha256(path.read_bytes())
    w.apply(DEV, edits.set_next_step("yeni"), before, "masa-ui", "handoff.next_step projeler-alfa")
    rows = db.list_vault_writes()
    assert rows[0][1:] == (DEV, before, sha256(path.read_bytes()), "masa-ui", "handoff.next_step projeler-alfa")
    assert "yeni" not in json.dumps(rows)
    db.close()


TOKEN, READ, HOST = "yaz", "oku", "127.0.0.1:8770"


@pytest.fixture
def app_client(tmp_path, vault):
    (tmp_path / "masa.toml").write_text('[paths]\nvault_root = "vault"\ncode_root = "code"\n', "utf-8")
    (tmp_path / "code").mkdir()
    (vault / "projeler" / "Yönetim" / "Yönetim.md").write_text(card_text("projeler-yonetim", []), "utf-8")
    app = create_app(config.load_config(tmp_path, 8770), TOKEN)
    app.state.hub.read_token = READ
    app.state.vault.refresh(publish=False)
    # yaşam döngüsü (startup) başlatılmaz: yoklayıcılar gerçek ev dizinine bakmasın (test_p31 ile aynı)
    yield TestClient(app, base_url=f"http://{HOST}"), app
    app.state.db.close()


def _ws(client, token):
    ws = client.websocket_connect("/ws/control", headers={"host": HOST})
    ws.__enter__()
    ws.send_text(json.dumps({"v": 1, "id": "h", "cmd": "hello", "data": {"token": token, "protocol_version": 1}}))
    assert ws.receive_json()["ok"]
    return ws


def _call(ws, cmd, data, rid="1"):
    ws.send_text(json.dumps({"v": 1, "id": rid, "cmd": cmd, "data": data}))
    while True:
        msg = ws.receive_json()
        if msg.get("id") == rid:
            return msg


def test_daemon_onerili_yazma_uctan_uca(app_client, vault):
    client, app = app_client
    ws = _ws(client, TOKEN)
    prop = _call(ws, "vault.propose", {"kind": "handoff.next_step", "project_id": "projeler-alfa", "value": "P30"})
    assert prop["ok"], prop
    assert prop["data"]["path"] == "projeler/Alfa/Alfa - devir.md"
    assert any(x["op"] == "add" and "P30" in x["text"] for x in prop["data"]["diff"])
    assert "P30" not in (vault / DEV).read_text("utf-8")  # öneri yazmaz
    out = _call(ws, "vault.apply", {"kind": "handoff.next_step", "project_id": "projeler-alfa", "value": "P30",
                                    "base_sha256": prop["data"]["sha256"]}, "2")
    assert out["data"]["status"] == "written"
    assert "**Sıradaki Adım:** P30" in (vault / DEV).read_text("utf-8")
    assert app.state.db.list_vault_writes()[0][4] == "masa-ui"
    again = _call(ws, "vault.apply", {"kind": "handoff.next_step", "project_id": "projeler-alfa", "value": "P31",
                                      "base_sha256": prop["data"]["sha256"]}, "3")
    assert again["data"]["status"] == "conflict" and again["data"]["proposal"]["sha256"] == out["data"]["sha256"]


def test_daemon_gorev_ve_proje_kimligi_denetimi(app_client, vault):
    client, app = app_client
    ws = _ws(client, TOKEN)
    task = app.state.vault.tasks()[0]
    r = _call(ws, "vault.propose", {"kind": "task.status", "target": task.id, "value": "bitti"})
    assert r["ok"] and r["data"]["path"] == PANO_REL
    assert _call(ws, "vault.propose", {"kind": "task.status", "target": "uydurma", "value": "x"}, "2")["error"][
        "code"] == "not_found"
    assert _call(ws, "vault.propose", {"kind": "worker.remove", "project_id": "../ozel", "target": OLD}, "3")[
        "error"]["code"] == "not_found"
    fresh = datetime.now().strftime("%Y-%m-%d %H:%M") + " · claude · şimdi çalışan"
    (vault / CARD).write_text(card_text("projeler-alfa", [OLD, fresh]), "utf-8")
    r = _call(ws, "vault.propose", {"kind": "worker.remove", "project_id": "projeler-alfa", "target": fresh}, "4")
    assert r["error"]["code"] == "bad_request"


def test_mcp_oku_tokeni_yazamaz(app_client, vault):
    client, _app = app_client
    ws = _ws(client, READ)
    for cmd, data in (("vault.propose", {"kind": "handoff.next_step", "project_id": "projeler-alfa", "value": "x"}),
                      ("vault.apply", {"kind": "handoff.next_step", "project_id": "projeler-alfa", "value": "x",
                                       "base_sha256": "0" * 64}),
                      ("terminal.set_hidden", {"id": "t", "hidden": False})):
        assert _call(ws, cmd, data)["error"]["code"] == "unauthorized"
    assert "x" not in (vault / DEV).read_text("utf-8").split("Sıradaki Adım:**")[1][:3]


# --- gizli oturum (K21) ---

def _fake_term(tid: str, hidden: bool, sids: set[str], title: str = "önemli konu") -> SimpleNamespace:
    return SimpleNamespace(id=tid, launch_id="l" + tid, hidden=hidden, session_ids=sids, profile="claude",
                           project_id=None, worktree_id=None, account_id=None, account_label=None, title=title,
                           cwd=Path("C:/x"), last_session_id=next(iter(sids), None), seal=None, started_at=1_000,
                           session=SimpleNamespace(exited=False))


def test_geri_yukleme_duzenine_gizli_baslik_girmez():
    terms = SimpleNamespace(terminals={"a": _fake_term("a", True, {"s1"}), "b": _fake_term("b", False, {"s2"})})
    keeper = LayoutKeeper(None, None, terms, SimpleNamespace(profiles={}), dict)
    items = {x["key"]: x for x in keeper.capture()}
    assert items["a"]["title"] == "claude" and items["a"]["hidden"] is True
    assert items["b"]["title"] == "önemli konu" and items["b"]["hidden"] is False
    assert "önemli" not in json.dumps(items["a"], ensure_ascii=False)


def _transcript(cfg: Path, sid: str, prompt: str) -> Path:
    f = cfg / "projects" / "C--code-alfa" / f"{sid}.jsonl"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps({"type": "user", "cwd": "C:\\code\\alfa", "timestamp": "2026-11-17T10:00:00Z",
                             "message": {"role": "user", "content": prompt}}) + "\n", "utf-8")
    return f


SID = "11111111-2222-3333-4444-555555555555"


def test_sonradan_gizlenen_oturumun_turlari_ve_fts_silinir(tmp_path):
    db = Database(tmp_path / "masa.db", MIGRATIONS)
    cfg = tmp_path / "claude"
    _transcript(cfg, SID, "gizlisözcük içeren istem")
    idx = Indexer(db.path)
    idx.run([Root(cfg, None)])
    store = HistoryStore(db.path)
    hits = store.search(p.HistorySearchParams(query="gizlisözcük")).hits
    assert len(hits) == 1
    store.hide(SID)
    assert store.search(p.HistorySearchParams(query="gizlisözcük")).hits == []
    conn = idx.conn
    assert conn.execute("SELECT COUNT(*) FROM turns").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM turns_fts WHERE turns_fts MATCH 'gizlisozcuk*'").fetchone()[0] == 0
    # döküm büyüse de yeniden yazılmaz
    f = cfg / "projects" / "C--code-alfa" / f"{SID}.jsonl"
    with open(f, "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"type": "user", "cwd": "C:\\code\\alfa", "message": {"content": "ikinci gizli"}}) + "\n")
    idx.run([Root(cfg, None)])
    assert conn.execute("SELECT COUNT(*) FROM turns").fetchone()[0] == 0
    assert conn.execute("SELECT hidden, title FROM sessions WHERE id=?", (SID,)).fetchone() == (1, None)
    idx.close()
    store.close()
    db.close()


def test_once_gizlenen_oturum_hic_yazilmaz(tmp_path):
    db = Database(tmp_path / "masa.db", MIGRATIONS)
    store = HistoryStore(db.path)
    store.hide(SID.upper())  # kimlik büyük harfle gelse de
    cfg = tmp_path / "claude"
    _transcript(cfg, SID, "hiç görünmemeli")
    idx = Indexer(db.path)
    idx.run([Root(cfg, None)])
    assert idx.conn.execute("SELECT COUNT(*) FROM turns").fetchone()[0] == 0
    assert store.sessions(p.HistorySessionsParams()).sessions == []
    idx.close()
    store.close()
    db.close()


def test_gizleme_dizinleme_yarisinda_kazanir(tmp_path, monkeypatch):
    """Dizinleyici bayrağı okuduktan SONRA gizleme gelirse yazma işleminde yeniden denetlenir."""
    db = Database(tmp_path / "masa.db", MIGRATIONS)
    cfg = tmp_path / "claude"
    _transcript(cfg, SID, "yarış istemi")
    store = HistoryStore(db.path)
    idx = Indexer(db.path)
    real = idx._ingest

    def late(*a, **kw):
        store.hide(SID)  # dosya okunduktan, işlem başlamadan önce
        return real(*a, **kw)

    monkeypatch.setattr(idx, "_ingest", late)
    idx.run([Root(cfg, None)])
    assert idx.conn.execute("SELECT COUNT(*) FROM turns").fetchone()[0] == 0
    idx.close()
    store.close()
    db.close()


def test_terminal_gizli_anahtari_ve_ozel_varsayilan(app_client, vault):
    client, app = app_client
    mgr = app.state.terminals
    hidden: list[str] = []
    mgr.on_hidden_session = hidden.append
    assert mgr.default_hidden(vault / "ozel") is True
    assert mgr.default_hidden(vault / "projeler") is False
    assert mgr.default_hidden(Path("C:/baska/ozel")) is False
    (vault / ".depolar").mkdir()
    assert mgr.default_hidden(vault / ".depolar") is True
    assert mgr.default_hidden(Path("C:/x") / vault.name / "ozel" / "alt") is True  # P29 kuralı (yapılandırılmış vault adıyla)
    (vault / "projeler" / "Kacis").parent.mkdir(exist_ok=True)
    _mklink(vault / "projeler" / "Kacis", vault / "ozel")
    assert mgr.default_hidden(vault / "projeler" / "Kacis") is True  # junction ozel'e çıkıyor
    term = _fake_term("t1", False, {"s1", "s2"})
    term.model = lambda: p.Terminal(id="t1", launch_id="l1", profile="claude", hidden=term.hidden, title="x",
                                    cwd="C:\\x", status="running", started_at=0, last_activity_at=0)
    mgr.terminals["t1"] = term
    ws = _ws(client, TOKEN)
    r = _call(ws, "terminal.set_hidden", {"id": "t1", "hidden": True})
    assert r["ok"] and r["data"]["hidden"] is True and sorted(hidden) == ["s1", "s2"]
    mgr.bind_session("lt1", "s3")  # gizliyken başlayan yeni oturum da
    assert hidden[-1] == "s3"
    _call(ws, "terminal.set_hidden", {"id": "t1", "hidden": False}, "2")
    mgr.bind_session("lt1", "s4")
    assert "s4" not in hidden
    del mgr.terminals["t1"]


def test_mcp_gizli_terminal_ve_ajani_gormez(app_client):
    client, app = app_client
    hub = app.state.hub
    hub.hidden_terminals = lambda: {"t1"}
    hub.hidden_sessions = lambda: {"s1"}
    snap = {"terminals": [{"id": "t1", "launch_id": "l", "hidden": True}, {"id": "t2", "launch_id": "m"}],
            "agents": [{"session_id": "s1", "terminal_id": None}, {"session_id": "s9", "terminal_id": "t1"},
                       {"session_id": "s5", "terminal_id": "t2"}],
            "attention": [{"session_id": "s1"}], "restore": {"items": []}}
    out = hub.redact_result("snapshot", snap)
    assert [t["id"] for t in out["terminals"]] == ["t2"]
    assert [a["session_id"] for a in out["agents"]] == ["s5"]
    assert out["attention"] == [] and out["restore"] is None
    acts = hub.redact_result("activity.list", {"items": [{"terminal_id": "t1"}, {"session_id": "s1"}, {"id": "x"}]})
    assert acts["items"] == [{"id": "x"}]
    assert hub._redact_event("agent.updated", {"session_id": "s1"}) is False
    assert hub._redact_event("terminal.exited", {"id": "t1"}) is False
    assert hub._redact_event("restore.changed", {}) is False
    assert hub._redact_event("tasks.changed", {"tasks": []}) is True

    def boom():
        raise RuntimeError

    hub.hidden_terminals = boom  # süzgeç bozulursa sızıntı değil, tam gizlilik
    assert hub.redact_result("snapshot", snap)["terminals"] == []


def test_mcp_gercek_snapshot_gizli_terminali_icermez(app_client):
    client, app = app_client
    mgr = app.state.terminals
    term = _fake_term("t1", True, {"s1"})
    term.model = lambda: p.Terminal(id="t1", launch_id="l1", profile="claude", hidden=True, title="gizli konu",
                                    cwd="C:\\x", status="running", started_at=0, last_activity_at=0)
    mgr.terminals["t1"] = term
    try:
        read = _call(_ws(client, READ), "snapshot", {})
        write = _call(_ws(client, TOKEN), "snapshot", {})
        assert read["ok"] and "gizli konu" not in json.dumps(read, ensure_ascii=False)
        assert any(t["id"] == "t1" for t in write["data"]["terminals"])
    finally:
        del mgr.terminals["t1"]

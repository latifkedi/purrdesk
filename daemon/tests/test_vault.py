"""P7 vault okuyucu: yalnız sentetik vault (tests/fixtures/vault); gerçek vault'a hiç dokunulmaz."""

import asyncio
import json
import os
import shutil
import time
from datetime import date, datetime
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from masa_daemon import config, protocol as p
from masa_daemon.app import create_app
from masa_daemon.ws_control import ControlError
from masa_daemon.vault import cards, devir, poller as poller_mod
from masa_daemon.vault.inbox import append_inbox
from masa_daemon.vault.limit import read_limit
from masa_daemon.vault.pano import parse_pano
from masa_daemon.vault.poller import Poller

FIXTURE = Path(__file__).parent / "fixtures" / "vault"
NOW = datetime(2026, 11, 12, 16, 0).timestamp()
LIMIT_T = 1794486059  # fixture limit.json "guncelleme"


class FakeHub:
    def __init__(self) -> None:
        self.events: list[tuple[str, object]] = []

    def publish(self, event: str, data: object) -> None:
        p.EVENTS[event].model_validate(data.model_dump(mode="json"))  # yük şemaya uymalı
        self.events.append((event, data))

    def names(self) -> list[str]:
        return [e for e, _ in self.events]


@pytest.fixture
def vault(tmp_path):
    dst = tmp_path / "vault"
    shutil.copytree(FIXTURE, dst)
    return dst


@pytest.fixture
def hub():
    return FakeHub()


def write(path: Path, text: str, bump_s: int = 2) -> None:
    """Yazar ve mtime'ı ileri alır (yoklama imzası kesin değişsin)."""
    before = path.stat().st_mtime_ns if path.exists() else time.time_ns()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode("utf-8"))
    os.utime(path, ns=(before + bump_s * 10**9,) * 2)


def make(vault, hub, now=NOW):
    clock = [now]
    pl = Poller(vault, hub, clock=lambda: clock[0])
    return pl, clock


# --- okuma ---

def test_proje_kesfi_kimlik_ve_kapali_liste(vault, hub):
    pl, _ = make(vault, hub)
    by_id = {x.id: x for x in pl.projects()}
    # Bozuk (kapanışsız frontmatter), E4, ozel/ ve .depolar/ dışarıda; arşiv ve klasörsüz içeride
    assert set(by_id) == {"projeler-alfa", "projeler-beta", "projeler-eski"}
    alfa = by_id["projeler-alfa"]
    assert (alfa.name, alfa.status, alfa.folder) == ("Alfa", "aktif", "C:\\Sentetik\\alfa")
    assert alfa.phase == 'M1 "deneme" sürüyor' and alfa.next_action == "Önce A sonra B"
    assert alfa.updated == "2026-11-11"
    assert by_id["projeler-beta"].folder is None  # klasörsüz: terminal açılamaz
    assert by_id["projeler-eski"].status == "arşiv"


def test_sans_yok_calisan_satirlari_bayatlik(vault, hub):
    pl, _ = make(vault, hub)
    workers = {w.text: w.stale for w in pl.projects()[0].workers}
    assert workers == {
        "2026-11-12 15:35 · yönetim/executor · taze iş": False,   # 25 dk
        "2026-11-12 11:00 · yönetim/executor · eski iş": True,    # 5 saat
        "saatsiz serbest satır": False,
    }  # HTML yorumu satırı alınmaz


def test_devir_kalin_basliklar_ve_kararlar(vault, hub):
    pl, _ = make(vault, hub)
    d = pl.detail("projeler-alfa")
    assert d.handoff.active_goal == "Sentetik hedef."
    assert d.handoff.last_step == "Üçüncü adım bitti."
    assert d.handoff.next_step == "Dördüncü adım."
    assert d.handoff.open_question == "Ada'e sorulacak: <b>kalın</b> mı?"  # düz metin, olduğu gibi
    assert d.handoff.raw is None
    assert d.decisions == [f"2026-11-0{i} · karar {s}" for i, s in
                           [(3, "üç"), (4, "dört"), (5, "beş"), (6, "altı"), (7, "yedi")]]
    assert d.git is None


def test_devir_biçim_tutmazsa_ham_ilk_20_satir(vault, hub):
    pl, _ = make(vault, hub)
    d = pl.detail("projeler-beta")
    assert d.handoff.active_goal is None
    assert len(d.handoff.raw.splitlines()) == 20 and d.handoff.raw.startswith("# Beta - devir")
    assert pl.detail("projeler-eski").handoff is None  # devir dosyası yok
    assert pl.detail("projeler-eski").decisions == []


def test_pano_gorevleri(vault, hub):
    pl, _ = make(vault, hub)
    t = pl.tasks()
    assert [x.title for x in t] == ["İlk görev", "İkinci görev"]  # "Biten görevler" tablosu girmez
    assert (t[0].project, t[0].model, t[0].status, t[0].started) == (
        "Alfa", "sonnet", "bayat", "2026-11-12 15:35")  # P26: 24 sa'ten eski çalışıyor = bayat
    assert len({x.id for x in t}) == 2
    assert len(parse_pano("## Açık görevler\n| a | b | c | d | e | f |\n| a | b | c | d | e | f |\n")) == 2
    ids = [x.id for x in parse_pano("## Açık görevler\n" + "| t | P | G | y | m | d |\n" * 2)]
    assert len(set(ids)) == 2  # aynı satır iki kez: kimlik çakışmaz


def test_limit_olcum_saati_ve_bayatlik(vault, hub):
    pl, clock = make(vault, hub, now=LIMIT_T + 60)
    lim = pl.limit()
    assert (lim.five_hour_pct, lim.weekly_pct, lim.measured_at, lim.stale) == (32.0, 41.0, LIMIT_T * 1000, False)
    clock[0] = LIMIT_T + 31 * 60
    assert pl.limit().stale is True and pl.limit().measured_at == LIMIT_T * 1000


@pytest.mark.parametrize("body", ["", "{", "[]", '{"guncelleme": "x", "five_hour": 5}',
                                  '{"guncelleme": true, "five_hour": {"kullanilan": -3}}'])
def test_limit_bozuk_dosya_uydurmaz(tmp_path, body):
    f = tmp_path / "limit.json"
    f.write_text(body, encoding="utf-8")
    lim = read_limit(f, int(NOW * 1000))
    assert (lim.five_hour_pct, lim.weekly_pct, lim.measured_at, lim.stale) == (None, None, None, True)
    assert read_limit(tmp_path / "yok.json", 0).stale is True


def test_limit_sifirlanma_saatini_tasir(tmp_path):
    f = tmp_path / "limit.json"
    f.write_text('{"guncelleme": 1766000000, "five_hour": {"kullanilan": 5, "sifirlanma": 1766009000},'
                 ' "seven_day": {"kullanilan": 7, "sifirlanma": "x"}}', encoding="utf-8")
    lim = read_limit(f, 1766000000_000)
    assert (lim.five_hour_resets_at, lim.weekly_resets_at, lim.weekly_pct) == (1766009000_000, None, 7.0)


def test_e4_ve_ozel_hicbir_yanitta_yok(vault, hub):
    pl, _ = make(vault, hub)
    assert pl.detail("projeler-gizli") is None
    for cid in ("tuzak-ozel", "tuzak-projeler-ozel", "tuzak-depolar", "projeler-bozuk"):
        assert pl.detail(cid) is None
    dump = json.dumps([x.model_dump() for x in pl.projects()] + [x.model_dump() for x in pl.tasks()])
    dump += "".join(pl.detail(x.id).model_dump_json() for x in pl.projects())
    for forbidden in ("GIZLI", "Gizli", "Tuzak", "tuzak"):
        assert forbidden not in dump
    assert cards.is_closed(vault, vault / "ozel" / "x.md") and cards.is_closed(vault, vault / ".depolar" / "x.md")
    assert cards.is_closed(vault, vault.parent / "disarida.md")
    assert not cards.is_closed(vault, vault / "projeler" / "Alfa" / "Alfa.md")


def test_frontmatter_ayristirici():
    fm = cards.parse_frontmatter('---\r\nid: x\r\nklasör: C:\\a\\b\r\nm: \'tek\'\'li\'\r\nz: "q\\"w"\r\n---\r\n')
    assert fm == {"id": "x", "klasör": "C:\\a\\b", "m": "tek'li", "z": 'q"w'}
    assert cards.parse_frontmatter("---\nid: x\n") is None
    assert cards.parse_frontmatter("başlık yok\n") is None
    assert cards.parse_frontmatter("") is None


def test_kararlar_ve_devir_baslik_yoksa():
    assert devir.parse_decisions("# Sadece başlık\nmetin") == []
    assert devir.parse_handoff("").raw is None


# --- yoklama ve olaylar ---

def test_dosya_degisince_olay_yayilir(vault, hub):
    pl, _ = make(vault, hub)
    assert hub.events == []  # ilk kurulum olay yaymaz
    pl.refresh()
    assert hub.events == []  # değişiklik yoksa sessiz

    card = vault / "projeler" / "Alfa" / "Alfa.md"
    write(card, card.read_text("utf-8").replace("durum: aktif", "durum: durdu"))
    pl.refresh()
    assert hub.names() == ["projects.changed", "project.updated"]
    assert next(x for x in hub.events[0][1].projects if x.id == "projeler-alfa").status == "durdu"
    assert hub.events[1][1].project.id == "projeler-alfa"

    hub.events.clear()
    kar = vault / "projeler" / "Alfa" / "Alfa - kararlar.md"
    write(kar, kar.read_text("utf-8") + "## 2026-11-08 · karar sekiz\n")
    pl.refresh()
    assert hub.names() == ["project.updated"]  # kart aynı: projects.changed yok
    assert hub.events[0][1].decisions[-1] == "2026-11-08 · karar sekiz"

    hub.events.clear()
    pano = vault / "projeler" / "Yönetim" / "Yönetim - devir.md"
    write(pano, pano.read_text("utf-8").replace("| çalışıyor |", "| bitti |"))
    pl.refresh()
    assert hub.names() == ["tasks.changed"]

    hub.events.clear()
    lim = vault / ".runtime" / "limit.json"
    write(lim, lim.read_text("utf-8").replace('"kullanilan": 32', '"kullanilan": 50'))
    pl.refresh()
    assert hub.names() == ["limit.updated"] and hub.events[0][1].five_hour_pct == 50.0


def test_yeni_ve_silinen_proje_izlenen_kume_yeniden_kurulur(vault, hub):
    pl, _ = make(vault, hub)
    write(vault / "projeler" / "Yeni" / "Yeni.md",
          "---\ntype: proje\nid: projeler-yeni\nsensitivity: E2\n---\n# Yeni\n")
    pl.refresh()
    assert hub.names() == ["projects.changed", "project.updated"]
    assert "projeler-yeni" in {x.id for x in hub.events[0][1].projects}
    hub.events.clear()
    (vault / "projeler" / "Yeni" / "Yeni.md").unlink()
    pl.refresh()
    assert hub.names() == ["projects.changed"]
    assert "projeler-yeni" not in {x.id for x in hub.events[0][1].projects}
    # E4'e çevrilen kart listeden düşer
    hub.events.clear()
    beta = vault / "projeler" / "Beta" / "Beta.md"
    write(beta, beta.read_text("utf-8").replace("sensitivity: E2", "sensitivity: E4"))
    pl.refresh()
    assert "projeler-beta" not in {x.id for x in hub.events[0][1].projects}


def test_zaman_gecince_bayatlik_dosya_degismeden_olay(vault, hub):
    pl, clock = make(vault, hub, now=LIMIT_T + 60)
    clock[0] = LIMIT_T + 31 * 60
    pl.refresh()
    assert "limit.updated" in hub.names() and hub.events[-1][1].stale is True
    hub.events.clear()
    clock[0] += 3 * 3600  # "taze iş" satırı 2 saati aşar
    pl.refresh()
    assert hub.names() == ["projects.changed"]
    alfa = next(x for x in hub.events[0][1].projects if x.id == "projeler-alfa")
    assert all(w.stale for w in alfa.workers[:2])


def test_bozuk_dosya_daemonu_dusurmez_ve_sonraki_turda_yeniden_denenir(vault, hub, monkeypatch, caplog):
    pl, _ = make(vault, hub)
    alfa = vault / "projeler" / "Alfa" / "Alfa.md"
    write(alfa, alfa.read_text("utf-8").replace("durum: aktif", "durum: gizli-durum"))
    real = poller_mod.read_note
    fails = [True]

    def flaky(path):
        if path.name == "Alfa.md" and fails[0]:
            raise OSError("kilitli: SIR-ICERIK")
        return real(path)

    monkeypatch.setattr(poller_mod, "read_note", flaky)
    pl.refresh()  # okuma hatası: istisna dışarı sızmaz; fail-closed: eski görünür içerik de kalkar
    assert "projeler-alfa" not in {x.id for x in pl.projects()}
    assert "SIR-ICERIK" not in caplog.text  # içerik/ayrıntı loglanmaz
    fails[0] = False
    pl.refresh()  # değişmemiş dosya olsa bile yeniden denenir
    assert next(x for x in pl.projects() if x.id == "projeler-alfa").status == "gizli-durum"
    assert "projects.changed" in hub.names()


def test_gecersiz_utf8_ve_cop_dosyalar_dusurmez(vault, hub):
    pl, _ = make(vault, hub)
    (vault / "projeler" / "Cop").mkdir()
    (vault / "projeler" / "Cop" / "Cop.md").write_bytes(b"\xff\xfe\x00---\n\x80\x81 type: proje\n")
    (vault / "projeler" / "Cop" / "Cop - devir.md").write_bytes(os.urandom(5000))
    (vault / "projeler" / "Cop" / "Cop - kararlar.md").write_bytes(b"")
    pl.refresh()
    assert {x.id for x in pl.projects()} == {"projeler-alfa", "projeler-beta", "projeler-eski"}


def test_gercek_zamanli_dongu_en_gec_2_sn_icinde_olay(vault, hub):
    async def run() -> float:
        pl = Poller(vault, hub)
        await pl.start()
        try:
            await asyncio.sleep(0.1)
            card = vault / "projeler" / "Beta" / "Beta.md"
            write(card, card.read_text("utf-8").replace("faz: tasarım", "faz: kodlama"))
            t0 = time.monotonic()
            while not hub.events and time.monotonic() - t0 < 5:
                await asyncio.sleep(0.05)
            return time.monotonic() - t0
        finally:
            await pl.stop()

    elapsed = asyncio.run(run())
    assert elapsed <= 2.0 and hub.names()[0] == "projects.changed"


# --- inbox ---

def test_inbox_yalniz_sona_ekler_ve_satir_sonunu_korur(tmp_path):
    f = tmp_path / "inbox.md"
    eski = "# inbox\n- eski satır".encode("utf-8")  # sonda satır sonu yok
    f.write_bytes(eski)
    line = append_inbox(f, "yeni\nfikir   burada", today=date(2026, 11, 12))
    data = f.read_bytes()
    assert line == "- 2026-11-12 · Purrdesk · yeni fikir burada"
    assert data.startswith(eski) and data[len(eski):] == ("\n" + line + "\n").encode("utf-8")

    crlf = tmp_path / "crlf.md"
    crlf.write_bytes("# i\r\n- a\r\n".encode("utf-8"))
    append_inbox(crlf, "b", today=date(2026, 11, 12))
    assert crlf.read_bytes() == "# i\r\n- a\r\n- 2026-11-12 · Purrdesk · b\r\n".encode("utf-8")
    assert b"\n" not in crlf.read_bytes().replace(b"\r\n", b"")  # çıplak LF karışmaz

    with pytest.raises(ValueError):
        append_inbox(f, "   \n ")
    assert f.read_bytes() == data  # boş metin dosyaya dokunmaz


# --- WS uçtan uca ---

@pytest.fixture
def ws_app(tmp_path, vault):
    root = tmp_path / "root"
    root.mkdir()
    (root / "masa.toml").write_text(
        f'[paths]\nvault_root = "{vault.as_posix()}"\ndata_dir = "data"\n', encoding="utf-8")
    return create_app(config.load_config(root, 8770), "t0k")


def _connect(client):
    ws = client.websocket_connect("/ws/control", headers={"origin": "http://tauri.localhost", "host": "127.0.0.1:8770"})
    ws.__enter__()
    ws.send_text(json.dumps({"v": 1, "id": "h", "cmd": "hello", "data": {"token": "t0k", "protocol_version": 1}}))
    assert ws.receive_json()["ok"] is True
    return ws


def _call(ws, cmd, data, rid="1"):
    ws.send_text(json.dumps({"v": 1, "id": rid, "cmd": cmd, "data": data}))
    return ws.receive_json()


def test_ws_snapshot_komutlar_ve_olay(ws_app, vault):
    with TestClient(ws_app, base_url="http://127.0.0.1:8770") as client:  # startup: yoklayıcı döner
        ws = _connect(client)
        try:
            snap = _call(ws, "snapshot", {})["data"]
            assert {x["id"] for x in snap["projects"]} == {"projeler-alfa", "projeler-beta", "projeler-eski"}
            assert [t["title"] for t in snap["tasks"]] == ["İlk görev", "İkinci görev"]
            assert snap["limit"]["five_hour_pct"] == 32.0 and snap["limit"]["measured_at"] == LIMIT_T * 1000
            assert snap["limit"]["stale"] == (time.time() - LIMIT_T > 30 * 60)  # saat enjekte edilmiyor
            assert "GIZLI" not in json.dumps(snap)

            got = _call(ws, "project.get", {"project_id": "projeler-alfa"}, rid="2")["data"]
            assert got["handoff"]["active_goal"] == "Sentetik hedef." and len(got["decisions"]) == 5
            err = _call(ws, "project.get", {"project_id": "projeler-gizli"}, rid="3")
            assert err["ok"] is False and err["error"]["code"] == "not_found"

            before = (vault / "inbox.md").read_bytes()
            assert _call(ws, "inbox.append", {"text": "ws ile gelen not"}, rid="4") == {
                "v": 1, "id": "4", "ok": True, "data": {}}
            after = (vault / "inbox.md").read_bytes()
            assert after.startswith(before) and after[len(before):].decode().rstrip("\r\n").endswith("· Purrdesk · ws ile gelen not")
            bad = _call(ws, "inbox.append", {"text": "   "}, rid="5")
            assert bad["error"]["code"] == "bad_request"

            beta = vault / "projeler" / "Beta" / "Beta.md"
            write(beta, beta.read_text("utf-8").replace("faz: tasarım", "faz: kodlama"))
            deadline = time.monotonic() + 3
            while ws_app.state.hub.seq == 0 and time.monotonic() < deadline:
                time.sleep(0.05)
            assert ws_app.state.hub.seq >= 1
            first = ws.receive_json()
            assert first["event"] == "projects.changed"
        finally:
            ws.__exit__(None, None, None)  # açık kalan soket istemci kapanışını takar


def test_vault_yoksa_bos_acilir(tmp_path):
    root = tmp_path / "r"
    root.mkdir()
    (root / "masa.toml").write_text('[paths]\nvault_root = "yok-vault"\ndata_dir = "data"\n', encoding="utf-8")
    app = create_app(config.load_config(root, 8770), "t0k")
    assert app.state.vault.projects() == [] and app.state.vault.tasks() == []
    with pytest.raises(ControlError):
        app.state.vault.project_get(p.ProjectGetParams(project_id="x"))
    with pytest.raises(ControlError):
        asyncio.run(app.state.vault.inbox_append(p.InboxAppendParams(text="x")))  # inbox.md yoksa oluşturmaz
    assert not (root / "yok-vault").exists()


# --- düzeltme turu: fail-closed gizlilik, klasör adları, eşzamanlı inbox ---

@pytest.mark.parametrize("fm,visible", [
    ("sensitivity: [E4]", False), ("sensitivity:\n- E4", False), ("Sensitivity: E4", False),
    ("sensitivity: E4 # not", False), ("sensitivity: Ｅ４", False), ("type: proje", False),
    ("sensitivity:", False), ("sensitivity: [E2, E3]", False), ("sensitivity: E2, E4", False),
    ("sensitivity: E5", False), ("sensitivity: \"E4\"", False), ("sensitivity: E2\nsensitivity: E4", False),
    ("sensitivity: E3", True), ("sensitivity: E2 # yorum", True), ("Sensitivity: e1", False),
    ("sensitivity: 'E0'", True), ("sensitivity: Ｅ２", False),
])
def test_is_visible_fail_closed(fm, visible):
    assert cards.is_visible(f"---\n{fm}\n---\n# x\n") is visible


def test_is_visible_kapanissiz_ve_frontmattersiz():
    assert not cards.is_visible("---\nsensitivity: E2\n") and not cards.is_visible("# x\n") and not cards.is_visible("")


def test_e4_biçimleri_kartta_ve_devirde_gizli(vault, hub):
    for i, fm in enumerate(["sensitivity: [E4]", "sensitivity:\n- E4", "Sensitivity: E4", "sensitivity: E4 # n", "sensitivity: Ｅ４"]):
        d = vault / "projeler" / f"X{i}"
        write(d / f"X{i}.md", f"---\ntype: proje\nid: x{i}\n{fm}\n---\n# X\n")
    write(vault / "projeler" / "Alfa" / "Alfa - devir.md", "---\nsensitivity: [E4]\n---\n- **Aktif Hedef:** SIZDI\n")
    pl, _ = make(vault, hub)
    assert {x.id for x in pl.projects()} == {"projeler-alfa", "projeler-beta", "projeler-eski"}
    assert pl.detail("projeler-alfa").handoff is None and "SIZDI" not in pl.detail("projeler-alfa").model_dump_json()


@pytest.mark.parametrize("name", ["Ozel", "OZEL", "özel", "Özel", ".Depolar", ".DEPOLAR"])
def test_kapali_klasor_adlari_buyuk_kucuk_harf(vault, hub, name):
    assert cards.is_closed(vault, vault / name / "x.md")
    write(vault / "projeler" / name / "T.md", "---\ntype: proje\nid: tuzak-b\nsensitivity: E2\n---\n# T\n")
    pl, _ = make(vault, hub)
    assert "tuzak-b" not in {x.id for x in pl.projects()}


def test_inbox_eszamanli_200_satir(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    f = tmp_path / "inbox.md"
    f.write_bytes(b"# inbox\n")
    with ThreadPoolExecutor(4) as ex:
        list(ex.map(lambda i: append_inbox(f, f"not {i}"), range(200)))
    lines = f.read_bytes().decode().splitlines()
    assert len(lines) == 201 and len({x for x in lines[1:]}) == 200


# --- 2. düzeltme turu: pano süzgeci, okuma hatası, üst düzey anahtar, süreçler arası inbox, imza ---

PANO_HEAD = (
    "---\ntype: devir\nsensitivity: E2\n---\n# Yönetim - devir\n\n## Açık görevler\n"
    "| Tarih | Proje | Görev | Yol | Model | Durum | Sonuç |\n|---|---|---|---|---|---|---|\n")


def _pano(vault, *rows):
    write(vault / "projeler" / "Yönetim" / "Yönetim - devir.md", PANO_HEAD + "\n".join(rows) + "\n")


def _events_dump(hub):
    return "".join(json.dumps(d.model_dump(mode="json"), ensure_ascii=False) for _, d in hub.events)


def test_pano_gizli_ve_bilinmeyen_proje_satiri_cikmaz(vault, hub):
    _pano(vault,
          "| 2026-11-12 15:35 | Alfa (Qt) | Açık görev | alt ajan | sonnet | çalışıyor | n |",
          "| 2026-11-12 15:36 | ＢＥＴＡ | Beta görevi | oturum | opus | bekliyor | n |",
          "| 2026-11-12 15:37 | Gizli | SIRGOREV | alt ajan | SIRMODEL | SIRDURUM | SIRNOT |",
          "| 2026-11-12 15:38 | Hayalet | HAYALETGOREV | y | m | d | n |",
          "| 2026-11-12 15:39 |  | BOSPROJE | y | m | d | n |")
    pl, _ = make(vault, hub)
    assert [x.title for x in pl.tasks()] == ["Açık görev", "Beta görevi"]
    dump = json.dumps([x.model_dump() for x in pl.tasks()], ensure_ascii=False)
    for forbidden in ("Gizli", "SIR", "Hayalet", "HAYALET", "BOSPROJE"):
        assert forbidden not in dump
    assert pl._visible_tasks()[1] == 3


def test_pano_proje_gorunurken_gizliye_donerse_satirlar_kalkar(vault, hub, caplog):
    _pano(vault, "| 2026-11-12 15:35 | Alfa | ALFAGOREV | y | m | d | n |")
    pl, _ = make(vault, hub)
    assert [x.title for x in pl.tasks()] == ["ALFAGOREV"]
    alfa = vault / "projeler" / "Alfa" / "Alfa.md"
    write(alfa, alfa.read_text("utf-8").replace("sensitivity: E2", "sensitivity: E4"))
    pl.refresh()
    assert pl.tasks() == [] and pl._visible_tasks()[1] == 1
    last = [d for e, d in hub.events if e == "tasks.changed"][-1]
    assert last.tasks == []
    assert "Alfa" not in caplog.text and "ALFAGOREV" not in caplog.text


def test_pano_olayinda_gizli_ad_yok(vault, hub):
    pl, _ = make(vault, hub)
    _pano(vault, "| t | Gizli | SIRGOREV | y | m | d | n |", "| t2 | Alfa | ALFAGOREV | y | m | d | n |")
    pl.refresh()
    assert "tasks.changed" in hub.names()
    assert "SIRGOREV" not in _events_dump(hub) and "Gizli" not in _events_dump(hub)


def _lock_note(monkeypatch, name):
    real = poller_mod.read_note

    def flaky(path):
        if path.name == name:
            raise OSError("kilitli: SIR-ICERIK")
        return real(path)

    monkeypatch.setattr(poller_mod, "read_note", flaky)
    return real


def test_okuma_hatasi_gorunur_icerigi_hemen_kaldirir_ve_ad_loglamaz(vault, hub, monkeypatch, caplog):
    pl, _ = make(vault, hub)
    alfa = vault / "projeler" / "Alfa" / "Alfa.md"
    write(alfa, alfa.read_text("utf-8").replace("durum: aktif", "durum: yeni-durum"))
    _lock_note(monkeypatch, "Alfa.md")
    pl.refresh()
    assert "projeler-alfa" not in {x.id for x in pl.projects()}  # fail-closed: eski görünür içerik yok
    assert "projects.changed" in hub.names()
    assert pl.detail("projeler-alfa") is None
    for secret in ("SIR-ICERIK", "Alfa", ".md", str(vault)):
        assert secret not in caplog.text
    n = len(hub.events)
    pl.refresh()
    assert len(hub.events) == n  # kalıcı hata olay yağdırmaz
    monkeypatch.undo()
    pl.refresh()
    assert next(x for x in pl.projects() if x.id == "projeler-alfa").status == "yeni-durum"


def test_devir_okuma_hatasi_detayi_ve_panoyu_kapatir(vault, hub, monkeypatch):
    _pano(vault, "| t | Alfa | ALFAGOREV | y | m | d | n |")
    pl, _ = make(vault, hub)
    assert pl.tasks() and pl.detail("projeler-alfa").handoff is not None
    pano = vault / "projeler" / "Yönetim" / "Yönetim - devir.md"
    write(pano, pano.read_text("utf-8") + "\n")
    alfa_devir = vault / "projeler" / "Alfa" / "Alfa - devir.md"
    write(alfa_devir, alfa_devir.read_text("utf-8") + "\n")
    _lock_note(monkeypatch, "Yönetim - devir.md")
    real = poller_mod.read_note

    def both(path):
        if path.name == "Alfa - devir.md":
            raise PermissionError("x")
        return real(path)

    monkeypatch.setattr(poller_mod, "read_note", both)
    pl.refresh()
    assert pl.tasks() == [] and pl.detail("projeler-alfa").handoff is None
    assert "tasks.changed" in hub.names() and "project.updated" in hub.names()


@pytest.mark.parametrize("fm,visible", [
    ("meta:\n  sensitivity: E2", False), ("meta:\n\tsensitivity: E2", False),
    ('"sensitivity": E4\nsensitivity: E2', False), ('sensitivity: E2\n"sensitivity": E4', False),
    ("'sensitivity': E4\nsensitivity: E2", False), ("sensitivity: E2\nmeta:\n  sensitivity: E4", False),
    ("meta:\n  sensitivity: E4\nsensitivity: E2", False), ("Sensitivity: E2\nSENSITIVITY: E2", False),
    ('"sensitivity": E2', False), ("'Sensitivity' : e1", False), ("sensitivity: E2\nbaska: x", True),
])
def test_is_visible_ust_duzey_ve_tek(fm, visible):
    assert cards.is_visible(f"---\n{fm}\n---\n# x\n") is visible


def test_inbox_cok_surecli_4x150_kayipsiz(tmp_path):
    import re
    import subprocess
    import sys
    f = tmp_path / "inbox.md"
    f.write_bytes(b"# inbox\n")
    src = str(Path(poller_mod.__file__).resolve().parents[2])
    code = ("import sys\nfrom pathlib import Path\nfrom masa_daemon.vault.inbox import append_inbox\n"
            "for i in range(150):\n    append_inbox(Path(sys.argv[2]), f'w{sys.argv[1]} n{i}')\n")
    env = {**os.environ, "PYTHONPATH": src}
    procs = [subprocess.Popen([sys.executable, "-c", code, str(w), str(f)], env=env) for w in range(4)]
    for pr in procs:
        pr.wait()
    assert all(pr.returncode == 0 for pr in procs)
    lines = f.read_bytes().decode("utf-8").splitlines()
    assert lines[0] == "# inbox" and len(lines) == 601
    assert all(re.fullmatch(r"- \d{4}-\d\d-\d\d · Purrdesk · w\d n\d+", x) for x in lines[1:])
    assert len(set(lines[1:])) == 600


def test_inbox_denetim_karakterleri_atilir(tmp_path):
    f = tmp_path / "inbox.md"
    f.write_bytes(b"")
    line = append_inbox(f, "a\x00b\x07c\u202ed\u202ae\u2066f\u2069g\x7fh\u200ei\u061cj tamam", today=date(2026, 11, 12))
    assert line == "- 2026-11-12 · Purrdesk · abcdefghij tamam"
    assert f.read_bytes() == (line + "\n").encode("utf-8")
    with pytest.raises(ValueError):
        append_inbox(f, "\x00\u202e \x07")


def test_inbox_kilit_dosyasi_vault_klasorune_yazmaz(tmp_path):
    f = tmp_path / "inbox.md"
    f.write_bytes(b"# i\n")
    append_inbox(f, "x")
    assert sorted(x.name for x in tmp_path.iterdir()) == ["inbox.md"]


def test_ayni_imzayla_e2_den_e4e_degisim_kacmaz(vault, hub):
    pl, _ = make(vault, hub)
    alfa = vault / "projeler" / "Alfa" / "Alfa.md"
    st = alfa.stat()
    text = alfa.read_bytes().decode("utf-8")
    assert "sensitivity: E2" in text
    alfa.write_bytes(text.replace("sensitivity: E2", "sensitivity: E4").encode("utf-8"))  # aynı boyut
    os.utime(alfa, ns=(st.st_atime_ns, st.st_mtime_ns))  # aynı mtime
    assert alfa.stat().st_size == st.st_size and alfa.stat().st_mtime_ns == st.st_mtime_ns
    for _ in range(poller_mod.RECHECK_EVERY):
        pl.refresh()
    assert "projeler-alfa" not in {x.id for x in pl.projects()}
    assert "projects.changed" in hub.names()


def test_periyodik_yeniden_okuma_degismeyen_icerikte_olay_uretmez(vault, hub):
    pl, _ = make(vault, hub)
    for _ in range(poller_mod.RECHECK_EVERY * 3):
        pl.refresh()
    assert hub.events == []


# --- 3. düzeltme turu ---

def test_pano_proje_hucresi_ham_yayinlanmaz_kanonik_ad_yazilir(vault, hub, caplog):
    _pano(vault,
          "| t1 | Alfa (GIZLIPROJE proje notu) | G1 | y | m | d | n |",
          "| t2 | [[Alfa]] | G2 | y | m | d | n |",
          "| t4 | [[Gizli]] | G4 | y | m | d | n |",
          "| t6 | ａｌｆａ | G6 | y | m | d | n |")
    pl, _ = make(vault, hub)
    got = [(t.title, t.project) for t in pl.tasks()]
    assert got == [("G1", "Alfa"), ("G2", "Alfa"), ("G6", "Alfa")], got
    assert "GIZLIPROJE" not in json.dumps([x.model_dump() for x in pl.tasks()], ensure_ascii=False)
    pl.refresh()
    assert "GIZLIPROJE" not in _events_dump(hub) + caplog.text


def test_pano_alinti_girdisi_kart_adi_onekiyle_eslesir_gizli_cikmaz(vault, hub):
    _pano(vault,
          "> **24.11 08:10 (şef, Alfa yeni tur):** `çalışıyor` ALFAIS",
          "> **24.11 08:11 (şef, Gizli proje işi):** `çalışıyor` SIRGOREV",
          "> **24.11 08:12 (şef, Alfalfa):** `çalışıyor` ONEKDEGIL",
          "> **24.11 08:13 (şef-2):** `çalışıyor` PROJESIZ")
    pl, _ = make(vault, hub)
    assert [(t.title, t.project) for t in pl.tasks()] == [("ALFAIS", "Alfa")]
    dump = json.dumps([x.model_dump() for x in pl.tasks()], ensure_ascii=False)
    for forbidden in ("Gizli", "SIR", "ONEK", "PROJESIZ"):  # Yönetim kartı yoksa projesiz girdi de çıkmaz
        assert forbidden not in dump


@pytest.mark.parametrize("cand", [
    "Alfa Gizli", "alfa gizli", "ALFA GİZLİ", "Alfa Gızlı", "Alfa Gizli yeni tur", "Alfa  Gizli", "[[Alfa Gizli]]",
    "Alfa Gizli:", "Alfa Gizli,x", "Alfa Gizli's", "Alfa Gizli2", "Alfa Gizli.", "Alfa Gizli!", "Alfa Gizli—",
    "ALFA GİZLİ:",
])
def test_pano_gizli_kart_adi_onek_eslemesinde_sizmaz(vault, hub, cand):
    alfa = vault / "projeler" / "Alfa" / "Alfa.md"
    gizli = vault / "projeler" / "Alfa Gizli" / "Alfa Gizli.md"
    write(gizli, alfa.read_text("utf-8").replace("sensitivity: E2", "sensitivity: E4")
          .replace("projeler-alfa", "projeler-alfa-gizli"))
    _pano(vault,
          f"| 2026-11-24 08:00 | {cand} | TABLOSIR | y | m | çalışıyor | |",
          f"> **24.11 08:10 (şef, {cand}):** `çalışıyor` ALINTISIR",
          f"- [sırada] {cand} · KISASIR · 24.11",
          "> **24.11 08:20 (şef, Alfa yeni tur):** `çalışıyor` ALFAIS")
    pl, _ = make(vault, hub)
    assert "projeler-alfa-gizli" not in {x.id for x in pl.projects()}
    assert [(t.title, t.project) for t in pl.tasks()] == [("ALFAIS", "Alfa")]
    assert "SIR" not in json.dumps([x.model_dump() for x in pl.tasks()], ensure_ascii=False)


@pytest.mark.parametrize("stem", ["[[]]", " ", "  ", ".", "..", "[[ ]]"])
def test_pano_bos_adli_gizli_kart_gorunur_alintiyi_yutmaz(vault, hub, stem):
    alfa = vault / "projeler" / "Alfa" / "Alfa.md"
    try:
        write(vault / "projeler" / stem / f"{stem}.md", alfa.read_text("utf-8").replace("sensitivity: E2", "sensitivity: E4")
              .replace("projeler-alfa", "projeler-bos-gizli"))
    except OSError:
        pytest.skip("dosya sistemi bu adı kabul etmiyor")
    _pano(vault,
          "> **24.11 08:20 (şef, Alfa yeni tur):** `çalışıyor` ALFAIS",
          "- [sırada] Alfa yeni · KISAIS · 24.11")
    pl, _ = make(vault, hub)
    assert "projeler-bos-gizli" not in {x.id for x in pl.projects()}
    assert sorted(t.title for t in pl.tasks()) == ["ALFAIS", "KISAIS"]


def test_pano_wikilink_takma_ad_kanonik_ada_eslesir():
    from masa_daemon.vault.pano import project_key
    assert project_key("[[Alfa|takma ad]]") == project_key("Alfa") == project_key("[[Alfa]]")
    assert project_key("[[Gizli]]") != project_key("Alfa")


def _hold_lock_proc(f, seconds):
    import subprocess
    import sys
    src = str(Path(poller_mod.__file__).resolve().parents[2])
    code = ("import sys, time\nfrom pathlib import Path\nfrom masa_daemon.vault.inbox import _file_lock\n"
            "with _file_lock(Path(sys.argv[1])):\n    print('ready', flush=True)\n"
            "    time.sleep(float(sys.argv[2]))\n")
    pr = subprocess.Popen([sys.executable, "-c", code, str(f), str(seconds)],
                          env={**os.environ, "PYTHONPATH": src}, stdout=subprocess.PIPE)
    assert pr.stdout.readline().strip() == b"ready"
    return pr


def test_inbox_append_kilitliyken_olay_dongusu_donmaz_ve_anlamli_hata(vault, hub, monkeypatch):
    from masa_daemon.vault import inbox as inbox_mod
    monkeypatch.setattr(inbox_mod, "LOCK_TIMEOUT", 1.0)
    f = vault / "inbox.md"
    f.write_bytes(b"# inbox\n")
    pl, _ = make(vault, hub)
    pr = _hold_lock_proc(f, 2.5)
    try:
        async def run():
            gaps, stop = [], [False]

            async def ticker():
                last = time.monotonic()
                while not stop[0]:
                    await asyncio.sleep(0.02)
                    now = time.monotonic()
                    gaps.append(now - last)
                    last = now

            t = asyncio.create_task(ticker())
            with pytest.raises(ControlError) as ei:
                await pl.inbox_append(p.InboxAppendParams(text="kilitli"))
            stop[0] = True
            await t
            return max(gaps), ei.value
        gap, err = asyncio.run(run())
    finally:
        pr.wait()
    assert gap < 0.5  # olay döngüsü beklerken de yanıt veriyordu
    assert err.code in p.ErrorCode.__args__ and "meşgul" in err.message
    assert f.read_bytes() == b"# inbox\n"  # veri kaybı/yarım satır yok
    asyncio.run(pl.inbox_append(p.InboxAppendParams(text="sonra")))  # kilit kalkınca çalışır
    assert f.read_bytes().decode().splitlines()[-1].endswith("· Purrdesk · sonra")


def test_inbox_bicim_karakterleri_atilir_zwj_zwnj_kalir(tmp_path):
    f = tmp_path / "inbox.md"
    f.write_bytes(b"")
    line = append_inbox(f, "a​b﻿c⁠d󠁁e󠁿f­g‌h‍i", today=date(2026, 11, 12))
    assert line == "- 2026-11-12 · Purrdesk · abcdefg‌h‍i"


def test_gorev_kimligi_ham_proje_hucresinden_bagimsiz():
    def ids(a, b):
        text = ("## Açık görevler" + "\n" + f"| 2026-11-12 15:35 | Alfa ({a}) | G | y | m | d | n |" + "\n"
                + f"| 2026-11-12 15:35 | Alfa ({b}) | G | y | m | d | n |" + "\n")
        return [t.id for t in parse_pano(text)]
    one, two = ids("X", "Y"), ids("Q", "R")
    assert one == two and len(set(one)) == 2  # ek değişince kimlik değişmez; sayaç ayırır
    assert ids("X", "Y")[0] == parse_pano("## Açık görevler" + "\n" + "| 2026-11-12 15:35 | Alfa | G | y | m | d | n |" + "\n")[0].id


def test_poller_dongusu_to_thread_ve_stop_await(vault, hub):
    import threading

    pl = poller_mod.Poller(vault, hub, interval=0.02)
    seen_threads: list[int] = []
    real_scan = pl._scan_and_load

    def spy_scan():
        seen_threads.append(threading.get_ident())
        return real_scan()

    pl._scan_and_load = spy_scan
    main_tid = threading.get_ident()

    async def run():
        await pl.start()
        runner = pl._runner
        assert runner is not None
        for _ in range(50):
            if seen_threads:
                break
            await asyncio.sleep(0.01)
        await pl.stop()
        assert runner.done()
        assert pl._runner is None

    asyncio.run(run())
    assert seen_threads and all(tid != main_tid for tid in seen_threads)


# --- ORTA ve DÜŞÜK bulgu düzeltmeleri: meşru YAML, NBSP, ... kapanışı ---

@pytest.mark.parametrize("fm", [
    'sensitivity: E2\nsource_refs: ["[[Ornek not (1)]]"]',
    'sensitivity: E2\nsource_refs: [\'[[Not 1]]\', "[[Not 2, ek]]"] # yorum',
    "sensitivity: E2\nsource_refs: [Ada'in sözü, Diğer not]",
    'sensitivity: E2\ntags: ["a, b", "c # d"]',
    "sensitivity: E2\nsonraki_eylem: 'Ada''in notu'",
    "sensitivity: E2\nson_tirnak: 'a'''",
    "sensitivity: E2\nbos_tek: ''\nbos_cift: \"\"",
    "sensitivity: E2\ntags:\n- sistem\n- ajan",
    "sensitivity: E2\nsource_refs:\n- \"[[Not: 1]]\"",
    "sensitivity: E2\n  # girintili yorum\nid: x",
    "sensitivity: E2\ntags:\n  # liste yorumu\n  - sistem",
    'sensitivity: E1\nsonraki_eylem: Ornek not\'de "(ornek ortak)" kararı → [[Ornek not - bağlam]]',
])
def test_is_visible_mesru_yaml_bicimleri_gorunur(fm):
    assert cards.is_visible(f"---\n{fm}\n---\n# x\n") is True
    assert cards.is_visible(f"---\r\n{fm}\r\n---\r\n# x\r\n") is True
    assert cards.is_visible(f"\ufeff---\n{fm}\n---\n# x\n") is True
    # Katı çit: sonda boşluklu `--- ` / `---\t` ve `...` kapanış değildir (Bulgu 3)
    assert cards.is_visible(f"--- \n{fm}\n--- \n# x\n") is False
    assert cards.is_visible(f"---\t\n{fm}\n...\n# x\n") is False
    assert cards.is_visible(f"---\n{fm}\n... \n# x\n") is False


def test_parse_frontmatter_ve_card_nokta_ve_bosluklu_kapanis_reddedilir():
    for bad in (
        "--- \ntype: proje\nid: projeler-nokta\nsensitivity: E2\n--- \n# Nokta\n",
        "---\ntype: proje\nid: projeler-nokta\nsensitivity: E2\n...\n# Nokta\n",
        "---\ntype: proje\nid: projeler-nokta\nsensitivity: E2\n... \n# Nokta\n",
    ):
        assert cards.parse_frontmatter(bad) is None
        assert cards.parse_card(Path("Nokta.md"), bad) is None
    good = "---\ntype: proje\nid: projeler-nokta\nsensitivity: E2\nsonraki_eylem: 'A''nın işi'\n---\n# Nokta\n"
    fm = cards.parse_frontmatter(good)
    assert fm is not None and fm["id"] == "projeler-nokta" and fm["sonraki_eylem"] == "A'nın işi"
    card = cards.parse_card(Path("Nokta.md"), good)
    assert card is not None and card.id == "projeler-nokta"


@pytest.mark.parametrize("text", [
    "---\nsensitivity: \u00a0E2\n---\n",
    "---\nsensitivity: E2\u00a0\n---\n",
    "---\nsensitivity: E2\u00a0#not\n---\n",
    "---\nsensitivity: E2\u3000#not\n---\n",
    "---\nsensitivity: E2\n\u00a0\n---\n",
    "---\u00a0\nsensitivity: E2\n---\n",
    "---\nsensitivity: E2\n---\u00a0\n",
    "---\nsensitivity: E2\na: ,foo\n---\n",
    "---\nsensitivity: E2\ntags:\n  - a\n - b\n---\n",
    "---\nsensitivity: E2\ntags: [a # ]\n---\n",
    "---\nsensitivity: E2\ntags: [\"a\" b]\n---\n",
    "---\nsensitivity: E2\nnot: 'a''\n---\n",
    "---\nsensitivity: E2\nnot: ''E2\n---\n",
    "---\nsensitivity: E2\n- yetim\n---\n",
    "---\nsensitivity:\n- E2\n---\n",
    "---\nsensitivity: E2\n  # e4\n---\n",
    "---\nsensitivity: E2\n  # sensitivity\n---\n",
    "  ---\nsensitivity: E2\n---\n",
    "\ufeff---\nsensitivity: E4\n---\n",
    "---\nsens\u0131\u0307tivity: E4\nsensitivity: E2\n---\n",
    "---\nsensitivity: E2\na: &a E4\nb: *a\n---\n",
    "---\nsensitivity: E2\n<<: *a\n---\n",
    "---\nsensitivity: !!str E2\n---\n",
])
def test_is_visible_nbsp_ve_atlatma_denemeleri_gizli(text):
    assert cards.is_visible(text) is False


def test_v04_p4_importer_e4_ve_e3_notlari_kapilari_ihlal_etmez(vault, hub, tmp_path):
    """v0.4 P4: importer'ın yazdığı E4 (ozel/) notu kapıda kesin gizli kalır, E3 (03-kaynaklar/) sızma yaratmaz."""
    from masa_daemon.importer import servis as importer_servis

    data_dir = tmp_path / "data"
    raw_dir = tmp_path / "dis-ham-veri"
    (data_dir / "kurulum").mkdir(parents=True, exist_ok=True)
    (data_dir / "kurulum" / "durum.json").write_text(
        json.dumps({
            "sihirbaz": {
                "lang": "tr",
                "vault_root": str(vault),
                "vault_mode": "yeni_iskelet",
                "raw_data_dir": str(raw_dir),
            }
        }),
        encoding="utf-8",
    )

    wa = tmp_path / "chat.txt"
    wa.write_text("15.11.2026 12:00 - Alex: GIZLI_SOHBET_IMZASI\n", encoding="utf-8")
    wa_res = importer_servis.commit_import(
        data_dir, source_id="whatsapp", file_path=str(wa), selected_sender="Alex", include_messages=True
    )
    e4_note = vault / wa_res["vault_note_rel"]
    assert e4_note.is_file()
    assert cards.is_visible(e4_note.read_text(encoding="utf-8")) is False

    bm = tmp_path / "bm.html"
    bm.write_text('<A HREF="https://docs.example.org">Docs</A>', encoding="utf-8")
    bm_res = importer_servis.commit_import(data_dir, source_id="bookmarks", file_path=str(bm))
    e3_note = vault / bm_res["vault_note_rel"]
    assert e3_note.is_file()
    assert cards.is_visible(e3_note.read_text(encoding="utf-8")) is True

    # Poller proje keşfi E4 notunu asla sızdırmaz ve mevcut proje kümesi değişmez.
    pl, _ = make(vault, hub)
    assert {x.id for x in pl.projects()} == {"projeler-alfa", "projeler-beta", "projeler-eski"}


def _kart(vault, ad, fm, *, tek=False):
    path = vault / "projeler" / (f"{ad}.md" if tek else f"{ad}/{ad}.md")
    write(path, f"---\n{fm}\n---\n# {ad}\n" if fm is not None else f"# {ad}\n")
    return path


def test_eksik_alanli_kart_yalniz_sayiyla_bildirilir(vault, hub):
    """Alanı eksik kart sessizce kaybolmaz: eksiğin türü ve sayısı yayınlanır, adı ve yolu yayınlanmaz."""
    p1, _ = make(vault, hub)
    ilk = p1.skipped_cards()
    assert ilk == p.SkippedCards(frontmatter=1)  # fixture Bozuk.md; Gizli (E4) sayılmaz
    _kart(vault, "Tursuz", "sensitivity: E1\nid: projeler-tursuz")
    _kart(vault, "Kimliksiz", "type: proje\nsensitivity: E1")
    duyarsiz = _kart(vault, "Duyarsiz", "type: proje\nid: projeler-duyarsiz")
    _kart(vault, "Yanlis", "type: proje\nid: projeler-yanlis\nsensitivity: orta")
    _kart(vault, "Basliksiz", None)
    # Sayılmayanlar: bilerek gizli, başka tür, sıradan tek dosya not, ek not
    _kart(vault, "Sir", "type: proje\nid: projeler-sir\nsensitivity: E4")
    _kart(vault, "Dizin", "type: dizin\nsensitivity: E1", tek=True)
    _kart(vault, "Notlar", None, tek=True)
    write(vault / "projeler" / "Alfa" / "arsiv" / "Eski not.md", "---\ntype: proje\n---\n")
    p1.refresh()
    assert p1.skipped_cards() == p.SkippedCards(frontmatter=2, sensitivity=2, type=1, id=1)
    olaylar = [d for e, d in hub.events if e == "projects.changed"]
    assert olaylar[-1].skipped_cards == p1.skipped_cards()
    dump = olaylar[-1].model_dump_json()
    assert not any(ad in dump for ad in ("Tursuz", "Kimliksiz", "Duyarsiz", "Yanlis", "Basliksiz", "Sir"))

    n = len(olaylar)
    p1.refresh()  # değişiklik yoksa olay yok
    assert len([1 for e, _ in hub.events if e == "projects.changed"]) == n

    write(duyarsiz, "---\ntype: proje\nid: projeler-duyarsiz\nsensitivity: E1\n---\n# Duyarsiz\n")
    p1.refresh()
    assert "projeler-duyarsiz" in {x.id for x in p1.projects()}
    assert p1.skipped_cards().sensitivity == 1

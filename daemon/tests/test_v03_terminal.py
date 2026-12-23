"""v0.3-terminal: oturum başlığı çıkarımı (custom-title/summary/ilk istem), E4 süzgeci ve etkin alt süreç izleme."""

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from masa_daemon import protocol as p
from masa_daemon.config import Config
from masa_daemon.db.register import MIGRATIONS_DIR
from masa_daemon.db.store import Database
from masa_daemon.history.ingest import (
    DISPLAY_TITLE_LEN,
    Indexer,
    Root,
    clean_title,
    read_session_title,
    truncate_title,
)
from masa_daemon.history.service import HistoryStore
from masa_daemon.terminal.manager import Terminal, TerminalManager, format_tool_label
from masa_daemon.ws_control import ControlHub

SID = "aaaaaaaa-1111-2222-3333-444444444444"
SID2 = "bbbbbbbb-1111-2222-3333-444444444444"
VAULT = "test-vault"


def _l(obj: dict) -> str:
    return json.dumps(obj, ensure_ascii=False) + "\n"


def _user(text: str, cwd: str = "C:\\code\\alfa", ts: str = "2026-12-02T10:00:00Z") -> str:
    return _l({"type": "user", "cwd": cwd, "timestamp": ts, "message": {"role": "user", "content": text}})


def _assistant(text: str = "Tamam.") -> str:
    return _l({"type": "assistant", "timestamp": "2026-12-02T10:00:05Z", "message": {"content": [{"type": "text", "text": text}]}})


def _session_file(cfg_dir: Path, sid: str, body: str, folder: str = "C--code-alfa") -> Path:
    f = cfg_dir / "projects" / folder / f"{sid}.jsonl"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(body, encoding="utf-8", newline="\n")
    return f


@pytest.fixture
def db(tmp_path: Path):
    d = Database(tmp_path / "masa.db", MIGRATIONS_DIR)
    yield d
    d.close()


def _index(db: Database, roots: list[Root]) -> None:
    idx = Indexer(db.path, lambda c: "alfa" if "alfa" in c else None, vault_name=VAULT)
    idx.run(roots)
    idx.close()


def test_clean_title_ansi_satir_sonu_yol_ve_bos():
    assert clean_title("\x1b[31mGiriş\x1b[0m\n\thatasını\r\ndüzelt", vault_name=VAULT) == "Giriş hatasını düzelt"
    assert clean_title("C:\\work\\alfa\\src\\App.tsx dosyasını onar", vault_name=VAULT) == "App.tsx dosyasını onar"
    assert clean_title("/opt/dev/proj/main.py incele", vault_name=VAULT) == "main.py incele"
    assert clean_title("   \n\t\x1b[32m\x1b[0m  ", vault_name=VAULT) is None
    assert clean_title(None, vault_name=VAULT) is None


def test_clean_title_komut_etiketleri():
    """/clear sonrası oturumun ilk satırı komut etiketidir: sekmede ve geçmişte ham etiket görünmesin."""
    def satir(ad, arg=""):
        return f"<command-name>{ad}</command-name>\n            <command-message>{ad[1:]}</command-message>\n            <command-args>{arg}</command-args>"
    assert clean_title(satir("/clear"), vault_name=VAULT) is None
    assert clean_title("<local-command-stdout>temizlendi</local-command-stdout>", vault_name=VAULT) is None
    assert clean_title(satir("/yayin-notu", "0.7.3 için"), vault_name=VAULT) == "/yayin-notu 0.7.3 için"
    assert clean_title(satir("/start-project-session"), vault_name=VAULT) == "/start-project-session"
    assert clean_title("<command-name> etiketini açıkla", vault_name=VAULT) == "<command-name> etiketini açıkla"


def test_clean_title_e4_ozel_sizdirmaz():
    assert clean_title("D:\\kasa\\test-vault\\ozel\\saglik.md", vault_name=VAULT) is None
    assert clean_title("ozel/gizli.md", vault_name=VAULT) is None
    assert clean_title(".depolar/sir.txt", vault_name=VAULT) is None
    # Normal cümlede geçen özel dosya yolu sızmadan ayıklanır
    got = clean_title("Notu incele D:\\kasa\\test-vault\\ozel\\butce.md lütfen", vault_name=VAULT)
    assert got == "Notu incele lütfen"
    assert "butce" not in (got or "") and "ozel" not in (got or "")


def test_truncate_title_uzun_ve_emoji_bolmez():
    long_text = "A" * 60
    cut = truncate_title(long_text, DISPLAY_TITLE_LEN)
    assert len(cut) == DISPLAY_TITLE_LEN and cut.endswith("…")

    # ZWJ aile emojisi ve bayrak emojisi ortadan bölünmez
    fam = "👨\u200d👩\u200d👧\u200d👦"
    flag = "🇹🇷"
    raw = (fam * 20) + (flag * 25)
    cut_emoji = truncate_title(raw, DISPLAY_TITLE_LEN)
    assert cut_emoji.endswith("…")
    assert "\u200d…" not in cut_emoji
    assert cut_emoji.count(fam) == 20
    assert cut_emoji.count(flag) == 19


def test_ingest_oncelik_custom_title_summary_ilk_istem_ve_artimli(db, tmp_path):
    cfg = tmp_path / "c1"
    f = _session_file(cfg, SID, _user("İlk kullanıcı istemi\nD:\\work\\alfa\\foo.py") + _assistant())
    _index(db, [Root(cfg, None)])
    st = HistoryStore(db.path)
    try:
        assert st.session(SID).session.title == "İlk kullanıcı istemi foo.py"

        # 2. parça: summary eklenir -> ilk istemi geçer
        with open(f, "a", encoding="utf-8", newline="\n") as fh:
            fh.write(_l({"type": "summary", "summary": "Yetkilendirme hatası düzeltildi"}))
        _index(db, [Root(cfg, None)])
        assert st.session(SID).session.title == "Yetkilendirme hatası düzeltildi"

        # 3. parça: sidechain custom-title yok sayılır
        with open(f, "a", encoding="utf-8", newline="\n") as fh:
            fh.write(_l({"type": "custom-title", "isSidechain": True, "customTitle": "Yan dal"}))
        _index(db, [Root(cfg, None)])
        assert st.session(SID).session.title == "Yetkilendirme hatası düzeltildi"

        # 4. parça: /rename (custom-title) -> summary'yi geçer
        with open(f, "a", encoding="utf-8", newline="\n") as fh:
            fh.write(_l({"type": "custom-title", "customTitle": "Oturum başlık çalışması"}))
        _index(db, [Root(cfg, None)])
        assert st.session(SID).session.title == "Oturum başlık çalışması"

        # 5. parça: yeni summary ve yeni tur gelse de önceki custom-title korunur
        with open(f, "a", encoding="utf-8", newline="\n") as fh:
            fh.write(_l({"type": "summary", "summary": "Daha yeni özet"}) + _user("Devam istemi"))
        _index(db, [Root(cfg, None)])
        assert st.session(SID).session.title == "Oturum başlık çalışması"

        # 6. parça: ikinci /rename en son başlığa günceller
        with open(f, "a", encoding="utf-8", newline="\n") as fh:
            fh.write(_l({"type": "custom-title", "customTitle": "Son yeniden adlandırma"}))
        _index(db, [Root(cfg, None)])
        assert st.session(SID).session.title == "Son yeniden adlandırma"
    finally:
        st.close()


def test_read_session_title_canli_ve_e4_fail_closed(tmp_path):
    cfg = tmp_path / "c1"
    long_prompt = "Terminal kapatma onay diyaloğu ve canlı başlık güncellemesi uçtan uca doğrulama görevi"
    f = _session_file(cfg, SID, _user(long_prompt) + _assistant())
    got = read_session_title(f, vault_name=VAULT)
    assert got is not None
    short, full = got
    assert len(short) <= DISPLAY_TITLE_LEN and short.endswith("…")
    assert full == long_prompt

    # E4 / ozel klasöründe hiçbir başlık dönmez
    f_priv = _session_file(cfg, SID2, _user("gizli başlık", cwd=f"C:\\x\\{VAULT}\\ozel\\not"), folder=f"C--x-{VAULT}-ozel")
    assert read_session_title(f_priv, vault_name=VAULT) is None

    # Normal klasörde ama satırda özel cwd -> fail-closed None
    f_leak = _session_file(cfg, "cccccccc-1111-2222-3333-444444444444",
                           _user("normal") + _user("sonra gizli", cwd=f"D:\\{VAULT}\\ozel"))
    assert read_session_title(f_leak, vault_name=VAULT) is None


def test_manager_canli_baslik_rename_gizli_ve_etkin_surec(tmp_path, monkeypatch):
    vault = tmp_path / VAULT
    vault.mkdir()
    proj = tmp_path / "code" / "alfa"
    proj.mkdir(parents=True)
    cfg = Config(
        root=tmp_path,
        vault_root=vault,
        code_root=tmp_path / "code",
        chef_dir=tmp_path,
        data_dir=tmp_path / "data",
        host="127.0.0.1",
        port=8770,
        max_terminals=8,
        profiles={
            "claude": {"command": "pwsh", "args": ["-Command", "claude"], "tool": "claude"},
            "agy": {"command": "pwsh", "args": ["-Command", "agy"], "tool": "agy"},
            "codex": {"command": "pwsh", "args": ["-Command", "codex"], "tool": "codex"},
            "pwsh": {"command": "pwsh", "args": []},
        },
    )
    hub = ControlHub("tok", {"127.0.0.1"}, "test")
    published: list[tuple[str, object]] = []
    hub.publish = lambda ev, data: published.append((ev, data))  # type: ignore[method-assign]
    mgr = TerminalManager(cfg, hub)
    mgr.project_roots = lambda: {"alfa": proj}
    mgr.project_names = lambda: {"alfa": "Alfa"}

    assert format_tool_label("claude", cfg.profiles["claude"]) == "Claude"
    assert format_tool_label("agy", cfg.profiles["agy"]) == "Antigravity"
    assert format_tool_label("codex", cfg.profiles["codex"]) == "Codex"
    assert format_tool_label("pwsh", cfg.profiles["pwsh"]) == "PowerShell"

    assert mgr._default_title("claude", "alfa", proj, False) == "Claude · Alfa"
    assert mgr._default_title("agy", "alfa", proj, False) == "Antigravity · Alfa"
    assert mgr._default_title("codex", None, tmp_path, False) == "Codex · Şef"
    assert mgr._default_title("claude", "alfa", proj, True) == "Claude"

    fake_sess = SimpleNamespace(exited=False, exit_code=None, last_activity_at=1, pty=SimpleNamespace(pid=1234))
    t_claude = Terminal("t1", "l1", "alfa", "claude", proj, fake_sess, title="Claude · Alfa", has_active_process=True)
    t_pwsh = Terminal("t2", "l2", "alfa", "pwsh", proj, fake_sess, title="PowerShell · Alfa", has_active_process=False)
    mgr.terminals["t1"] = t_claude
    mgr.terminals["t2"] = t_pwsh

    sess_path = _session_file(tmp_path / ".claude", SID, _user("Başlık testi uzun oturum açıklaması burada yer alıyor"))
    mgr.session_file = lambda _term, _sid: sess_path  # type: ignore[method-assign]
    t_claude.last_session_id = SID

    # 1. Canlı başlık tazeleme -> short + title_full + terminal.updated
    changed = asyncio.run(mgr.refresh_title("t1"))
    assert changed is True
    assert t_claude.title.endswith("…") and len(t_claude.title) <= DISPLAY_TITLE_LEN
    assert t_claude.title_full == "Başlık testi uzun oturum açıklaması burada yer alıyor"
    assert any(ev == "terminal.updated" and getattr(d, "id", None) == "t1" for ev, d in published)

    # 2. /rename sonrası poll_monitor_once canlı günceller + pwsh etkin süreç algılar
    with open(sess_path, "a", encoding="utf-8", newline="\n") as fh:
        fh.write(_l({"type": "custom-title", "customTitle": "Özel /rename Başlığı"}))
    busy_state = {"t1": True, "t2": True}
    mgr._process_checker = lambda _pid, is_shell: busy_state["t2" if is_shell else "t1"]
    asyncio.run(mgr.poll_monitor_once())
    assert t_claude.title == "Özel /rename Başlığı"
    assert t_pwsh.has_active_process is True

    # 2b. Kabukta Enter: izleyicinin sonraki turunu beklemeden yalnız o terminale bakılır, art arda Enter tek yoklama açar
    async def enter_yoklamasi() -> list[int]:
        bakilan: list[int] = []
        mgr._process_checker = lambda pid, _is_shell: bakilan.append(pid) or True
        t_pwsh.has_active_process = False
        mgr.notify_input("t2")
        mgr.notify_input("t1", enter=True)
        await asyncio.sleep(0.05)
        assert bakilan == []
        for _ in range(3):
            mgr.notify_input("t2", enter=True)
        await asyncio.sleep(0.2)
        return bakilan

    monkeypatch.setattr("masa_daemon.terminal.manager.ENTER_PROBE_S", 0.01)
    published.clear()
    assert asyncio.run(enter_yoklamasi()) == [1234]
    assert t_pwsh.has_active_process is True
    assert [d.id for ev, d in published if ev == "terminal.updated"] == ["t2"]

    # 3. Kullanıcı terminal.rename verirse otomatik başlık üstüne yazamaz
    asyncio.run(mgr.rename(p.TerminalRenameParams(id="t1", title="Kullanıcı Sekmesi")))
    assert t_claude.title == "Kullanıcı Sekmesi" and t_claude.user_renamed is True
    with open(sess_path, "a", encoding="utf-8", newline="\n") as fh:
        fh.write(_l({"type": "custom-title", "customTitle": "Ezmemeli"}))
    assert asyncio.run(mgr.refresh_title("t1", force=True)) is False
    assert t_claude.title == "Kullanıcı Sekmesi"

    # 4. Gizli yapılınca otomatik başlık ve title_full sıfırlanır
    t_claude.user_renamed = False
    t_claude.title = "Gizlenecek başlık"
    t_claude.title_full = "Gizlenecek tam başlık"
    asyncio.run(mgr.set_hidden(p.TerminalHiddenParams(id="t1", hidden=True)))
    assert t_claude.hidden is True
    assert t_claude.title == "Claude"
    assert t_claude.title_full is None

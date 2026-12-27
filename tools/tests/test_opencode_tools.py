"""OpenCode araç desteği: talimat keşfi, MCP yapılandırması, yalıtım durumu ve hesap CLI seçenekleri."""

import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "tools"))
import ajan_yalitim  # noqa: E402
import masa_mcp  # noqa: E402
import talimat  # noqa: E402


def test_talimat_opencode_ana_ve_hesap_dizini(tmp_path):
    ev = tmp_path / "ev"
    (ev / ".config" / "opencode").mkdir(parents=True)
    (ev / ".opencode-oc2" / "config" / "opencode").mkdir(parents=True)
    (ev / ".opencode-bos").mkdir()  # yalnız kök klasör: config/opencode yok, hedef eklenmez
    got = {(h.arac, h.yol.relative_to(ev).as_posix()) for h in talimat.kesfet(ev, ("opencode",))}
    assert got == {
        ("opencode", ".config/opencode/AGENTS.md"),
        ("opencode", ".opencode-oc2/config/opencode/AGENTS.md"),
    }
    assert "opencode" in talimat.ARACLAR


def test_talimat_blok_etiketi_opencode():
    m = talimat.BASLA_RE.search("<!-- masa:basla v1 sha256:" + "a" * 64 + " ek:0 arac:opencode -->")
    assert m is not None and m.group(4) == "opencode"


def test_mcp_print_config_opencode_komutu_ve_json():
    out = masa_mcp.print_config()
    assert "opencode mcp add masa --global --" in out
    assert '"mcp"' in out and '"servers"' in out and '"type": "local"' in out


def test_ajan_yalitim_durumunda_opencode_desteklenmiyor(tmp_path):
    rows = ajan_yalitim.durum(tmp_path / "ev")
    oc = [r for r in rows if r.get("arac") == "opencode"]
    assert oc and "desteklenmiyor" in oc[0]["durum"]


def test_kaldir_ozel_opencode_target_xdg_kesfinde(tmp_path, monkeypatch):
    import kaldir

    ev = tmp_path / "ev"
    ev.mkdir()
    monkeypatch.setenv("USERPROFILE", str(ev))
    hedef = tmp_path / "masa"
    hedef.mkdir()
    custom = tmp_path / "ozel cfg"
    (custom / "opencode").mkdir(parents=True)
    (hedef / "masa.toml").write_text(
        '[[accounts]]\nid = "oc9"\nlabel = "Ozel"\ntool = "opencode"\n[accounts.env]\n'
        f'XDG_CONFIG_HOME = "{custom.as_posix()}"\n', encoding="utf-8")
    roots = kaldir._opencode_config_klasorleri(hedef)
    assert any(str(r).replace("\\", "/").lower() == custom.as_posix().lower() for r in roots)
    got = talimat.kesfet(ev, ("opencode",), ekstra_opencode=tuple(roots))
    assert any(h.yol == custom / "opencode" / "AGENTS.md" for h in got)


def test_uzun_web_metninin_kesildigi_ajana_yazilir():
    uzun = masa_mcp.format_untrusted_web_data("https://ornek.com/", "ornek.com", "a" * (masa_mcp._BROWSER_TEXT_MAX + 7))
    assert "[kesildi: 7 karakter daha]" in uzun and uzun.endswith("</untrusted-web-data>")
    assert "kesildi" not in masa_mcp.format_untrusted_web_data("https://ornek.com/", "ornek.com", "kısa")


def test_ozel_veri_klasorundeki_daemon_bulunur(tmp_path, monkeypatch):
    monkeypatch.delenv("MASA_DAEMON_JSON", raising=False)
    monkeypatch.setattr(masa_mcp, "ROOT", tmp_path)
    son = Path("runtime") / "daemon.json"
    assert masa_mcp.daemon_json_path() == (tmp_path / "data").resolve() / son
    (tmp_path / "masa.toml").write_text('[paths]\ndata_dir = "veri"\n', encoding="utf-8")
    assert masa_mcp.daemon_json_path() == (tmp_path / "veri").resolve() / son
    (tmp_path / "masa.local.toml").write_text(f"[paths]\ndata_dir = '{tmp_path / 'baska'}'\n", encoding="utf-8")
    assert masa_mcp.daemon_json_path() == (tmp_path / "baska").resolve() / son
    (tmp_path / "masa.local.toml").write_text("bozuk [", encoding="utf-8")
    assert masa_mcp.daemon_json_path() == (tmp_path / "veri").resolve() / son

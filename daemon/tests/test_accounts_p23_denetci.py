"""P23 denetçi: saldırgan uç noktalar (enjeksiyon, geçiş, ana silme, süreçler arası kilit, eski biçim)."""

import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

from masa_daemon import accounts
from test_accounts_p23 import HDR, LOCAL, _call, _hello, _ids, _session, _toml_path, env  # noqa: F401


def _labels(root: Path) -> dict[str, str]:
    data = tomllib.loads((root / "masa.local.toml").read_text(encoding="utf-8"))
    return {a["id"]: a["label"] for a in data["accounts"]}


@pytest.mark.parametrize("label", [
    'a"b', 'a]b', '""" x', 'x\\', 'x\\"', "# yorum", "[[accounts]]", "[accounts.env]", "a\u2028b", "a\u0085b",
    "a\u2029b", "a\u200bb", "i̇", "'tek'", "a = b", "\u00e7\u015f\u011f",
])
def test_etiket_enjeksiyonu_gidis_donus_ve_hesap_sayisi_sabit(env, label):
    root, _ = env
    n_before = len(accounts.list_accounts(root)) if hasattr(accounts, "list_accounts") else None
    accounts.rename_account(root, "hesap2", label)
    data = tomllib.loads((root / "masa.local.toml").read_text(encoding="utf-8"))
    assert [a["id"] for a in data["accounts"]] == ["claude-ana", "hesap2", "codex-ana", "codex2", "agy1"]
    assert _labels(root)["hesap2"] == label.strip()
    assert data["accounts"][1]["env"]["CLAUDE_CONFIG_DIR"]  # env bloğu bozulmadı
    # ikinci kez adlandır, sonra sil: dosya geçerli kalır
    accounts.rename_account(root, "hesap2", "Son")
    accounts.set_default_account(root, "hesap2")
    accounts.remove_account(root, "hesap2")
    assert "hesap2" not in _labels(root)
    del n_before


@pytest.mark.parametrize("bad", ["../x", "..\\x", "C:\\x", "a\x00b", "hesap2/..", "", " hesap2", "HESAP2", "x" * 500])
def test_kimlikte_gecis_karakterleri_bulunamaz_dosya_ayni(env, bad):
    root, home = env
    path = root / "masa.local.toml"
    before = path.read_bytes()
    dirs = sorted(p.name for p in home.iterdir())
    for fn, args in ((accounts.remove_account, (bad,)), (accounts.rename_account, (bad, "X")),
                     (accounts.set_default_account, (bad,))):
        with pytest.raises(ValueError):
            fn(root, *args)
    assert path.read_bytes() == before
    assert sorted(p.name for p in home.iterdir()) == dirs


def test_protokolle_ana_silinemez_ve_masa_toml_hesabi(env):
    root, _ = env
    _, client = _session(root)
    with client, client.websocket_connect("/ws/control", headers=HDR) as ws:
        _hello(ws)
        for aid in ("claude-ana", "codex-ana"):
            r = _call(ws, "r" + aid, "account.remove", {"id": aid})
            assert not r["ok"] and r["error"]["code"] == "bad_request"
        r = _call(ws, "l", "account.list", {})
        assert "claude-ana" in _ids(r["data"]["accounts"])


def test_varsayilan_hesap_silinince_ilk_hesaba_duser(env):
    root, _ = env
    accounts.set_default_account(root, "hesap2")
    accounts.remove_account(root, "hesap2")
    cfg_accounts = accounts.validate_text(root, (root / "masa.local.toml").read_text(encoding="utf-8"))
    assert not any(a.default for a in cfg_accounts if a.tool == "claude")
    assert "default" not in (root / "masa.local.toml").read_text(encoding="utf-8").split("codex-ana")[0]


def test_crlf_dosya_bicimi_korunur_ve_islem_yapilir(env):
    root, _ = env
    path = root / "masa.local.toml"
    path.write_bytes(path.read_text(encoding="utf-8").replace("\n", "\r\n").encode("utf-8"))
    accounts.rename_account(root, "hesap2", "İş 2")
    accounts.set_default_account(root, "hesap2")
    accounts.remove_account(root, "codex2")
    assert _labels(root)["hesap2"] == "İş 2"
    assert "codex2" not in _labels(root)


def test_p17_p20_bicimli_eski_dosya(tmp_path: Path):
    """P17/P20 biçimi: yalnız [[accounts]] + [accounts.env], default alanı yok, sonda yeni satır yok."""
    (tmp_path / "masa.local.toml").write_text(
        '[[accounts]]\nid = "claude-ana"\nlabel = "Ana"\ntool = "claude"\norder = 1\n\n'
        '[[accounts]]\nid = "hesap2"\nlabel = "H2"\ntool = "claude"\norder = 2\n[accounts.env]\n'
        'CLAUDE_CONFIG_DIR = "C:\\\\x"', encoding="utf-8")
    accounts.set_default_account(tmp_path, "hesap2")
    accounts.rename_account(tmp_path, "claude-ana", "Kişisel")
    accounts.remove_account(tmp_path, "hesap2")
    assert _labels(tmp_path) == {"claude-ana": "Kişisel"}


def test_iki_hesap_set_default_ardisik_tek_isaret(env):
    root, _ = env
    accounts.set_default_account(root, "claude-ana")
    accounts.set_default_account(root, "hesap2")
    text = (root / "masa.local.toml").read_text(encoding="utf-8")
    assert text.count("default = true") == 1


_WORKER = r"""
import sys
from pathlib import Path
from masa_daemon import accounts
root = Path(sys.argv[1]); n = int(sys.argv[2])
for i in range(n):
    accounts.rename_account(root, sys.argv[3], f"{sys.argv[4]}{i}")
    accounts.set_default_account(root, sys.argv[3])
"""


def test_surecler_arasi_kilit_kayip_guncelleme_yok(env):
    """Üç ayrı süreç aynı dosyayı döngüyle yazar; sonuç geçerli TOML ve hiçbir hesap kaybolmaz."""
    root, _ = env
    src = str(Path(accounts.__file__).resolve().parents[1])
    procs = [
        subprocess.Popen([sys.executable, "-c", _WORKER, str(root), "15", aid, pre],
                         env={**__import__("os").environ, "PYTHONPATH": src},
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace")
        for aid, pre in (("hesap2", "A"), ("codex2", "B"), ("claude-ana", "C"))
    ]
    outs = [(p.communicate(timeout=120), p.returncode) for p in procs]
    for (so, se), rc in outs:
        assert rc == 0, se
    labels = _labels(root)
    assert set(labels) == {"claude-ana", "hesap2", "codex-ana", "codex2", "agy1"}
    assert labels["hesap2"] == "A14" and labels["codex2"] == "B14" and labels["claude-ana"] == "C14"
    assert not list(root.glob("*.tmp"))


def test_kilit_zaman_asimi_tutulan_kilitte_hata(env, monkeypatch):
    root, _ = env
    monkeypatch.setattr(accounts, "FILE_LOCK_TIMEOUT", 0.3)
    with accounts._locked(root):
        import threading
        err: list[BaseException] = []

        def other() -> None:
            try:
                accounts._acquire_file_lock(root)
            except BaseException as exc:  # noqa: BLE001
                err.append(exc)

        t = threading.Thread(target=other)
        t.start()
        t.join(5)
    assert err and isinstance(err[0], OSError)

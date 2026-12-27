"""Kontrol komutunun PowerShell sarmalı: yerel programın çıkış kodu ve PowerShell'in kendi hatası sonuca yansır."""

import shutil
import sys

import pytest

from masa_daemon.git import worktree_check as wk


def test_sarmal_komutu_kendi_satirinda_tutar():
    argv = wk._argv("npm test # hızlı")
    assert argv[-1].splitlines()[1] == "npm test # hızlı" and "exit $LASTEXITCODE" in argv[-1]
    assert "-NonInteractive" in argv and "-NoExit" not in argv


@pytest.mark.skipif(sys.platform != "win32" or not (shutil.which("pwsh") or shutil.which("powershell")), reason="PowerShell yok")
@pytest.mark.parametrize(("komut", "kod"), [
    ("cmd /c exit 7", 7), ("Write-Output 'tamam çş' # yorum", 0), ("Get-Item yok-boyle-dosya", 1), ("cmd /c exit 0", 0),
])
def test_powershell_cikis_kodu(tmp_path, komut, kod):
    out = wk.CheckRun(str(tmp_path), komut, timeout_s=60).run()
    assert out.exit_code == kod, out.output
    assert out.ok is (kod == 0)
    if "tamam" in komut:
        assert "tamam çş" in out.output

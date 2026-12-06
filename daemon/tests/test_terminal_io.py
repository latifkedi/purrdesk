"""P5 kabul: gerçek pwsh ile girdi/çıktı. Türkçe gidiş-dönüş, Ctrl+C, boyutlandırma, çıkış kodu, ortam."""

import json
import time

from conftest import ready


def test_turkce_karakter_gidis_donus(live):
    s = live.attach(live.open())
    ready(s)
    # yankıda iki parça ayrı görünür; birleşik metin yalnız komutun çıktısında olur
    s.type("Write-Output ('ğüşıöç' + 'ĞÜŞİÖÇ' + '─│┌')\r")
    s.until_text("ğüşıöçĞÜŞİÖÇ─│┌")
    assert "�" not in s.text()


def test_ctrl_c_calisan_komutu_keser(live):
    s = live.attach(live.open())
    ready(s)
    s.type("Start-Sleep -Seconds 60; Write-Output ('UYU'+'MADI')\r")
    time.sleep(1.5)
    t0 = time.monotonic()
    s.type("\x03")
    time.sleep(1)  # Ctrl+C konsolun girdi tamponunu da boşaltır; kullanıcı gibi bekle
    s.type("Write-Output ('KES'+'ILDI')\r")
    s.until_text("KESILDI", 15)
    assert time.monotonic() - t0 < 15
    assert "UYUMADI" not in s.text()


def test_boyutlandirma_sonrasi_pencere_boyutu(live):
    s = live.attach(live.open(), cols=100, rows=30)
    ready(s)
    s.ws.send(json.dumps({"type": "resize", "cols": 132, "rows": 41}))
    time.sleep(0.5)
    s.type("Write-Output ('W=' + $Host.UI.RawUI.WindowSize.Width + 'H=' + $Host.UI.RawUI.WindowSize.Height)\r")
    s.until_text("W=132H=41")


def test_cikis_kodu_exit_cercevesi_ve_olay(live):
    tid = live.open()
    s = live.attach(tid)
    ready(s)
    s.type("exit 7\r")
    s.until(lambda sc: any(f.get("type") == "exit" for f in sc.frames))
    assert [f for f in s.frames if f["type"] == "exit"] == [{"type": "exit", "exit_code": 7}]
    snap = live.call("snapshot", {})["data"]["terminals"]
    assert [(t["id"], t["status"], t["exit_code"]) for t in snap] == [(tid, "exited", 7)]
    # çıkmış terminale sonradan bağlanan da tamponu ve exit çerçevesini alır
    s2 = live.attach(tid)
    s2.until(lambda sc: any(f.get("type") == "exit" for f in sc.frames))
    assert "HAZIR" in s2.text()


def test_ortam_degiskenleri_ve_cwd(live):
    reply = live.call("terminal.open", {"profile": "pwsh"})
    term = reply["data"]
    s = live.attach(term["id"])
    ready(s)
    s.type("Write-Output ('T=' + $env:MASA_TERMINAL_ID + ';L=' + $env:MASA_LAUNCH_ID + ';U=' + $env:PYTHONUTF8"
           " + ';X=' + $env:TERM + ';P=' + (Get-Location).Path + ';')\r")
    s.until_text(";P=")
    s.until_text(f"T={term['id']};L={term['launch_id']};U=1;X=xterm-256color;")
    assert term["cwd"].lower() == str(live.cfg.vault_root).lower()
    assert f";P={term['cwd']}".lower() in s.text().replace("\r\n", "").lower()

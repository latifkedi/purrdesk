"""Araç/kurulum süreci çıktıktan sonra arkada kalan torun çıktı borusunu tutuyorsa daemon asılı kalmaz."""

from __future__ import annotations

import asyncio
import os
import signal
import sys
import threading
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from masa_daemon.araclar import mcp_dis, servis
from masa_daemon.setup.service import SetupService

TORUN_OMRU_SN = 25
AZAMI_BEKLEME_SN = 12


@pytest.fixture
def torunlu(tmp_path: Path) -> Any:
    """Çıktı borusunu devralan bir torun başlatıp hemen çıkan betiğin argv'si."""
    pid_dosyasi = tmp_path / "torun.pid"
    betik = tmp_path / "kur.py"
    betik.write_text(
        "import pathlib, subprocess, sys\n"
        f"t = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep({TORUN_OMRU_SN})'], stdout=sys.stdout, stderr=sys.stdout)\n"
        f"pathlib.Path({str(pid_dosyasi)!r}).write_text(str(t.pid))\n"
        "print('tamam', flush=True)\n", encoding="utf-8")
    yield [sys.executable, str(betik)]
    if pid_dosyasi.is_file():
        try:
            os.kill(int(pid_dosyasi.read_text()), signal.SIGTERM)
        except OSError:
            pass  # Windows'ta Job torunu zaten öldürmüştür


def _sureli(is_: Callable[[], Any]) -> Any:
    sonuc: list[Any] = []

    def kos() -> None:
        try:
            sonuc.append(is_())
        except Exception as exc:  # noqa: BLE001 - sonuç ana iş parçacığında denetlenir
            sonuc.append(exc)

    t = threading.Thread(target=kos, daemon=True)
    t.start()
    t.join(AZAMI_BEKLEME_SN)
    assert not t.is_alive(), "çağrı torun yüzünden asılı kaldı"
    return sonuc[0]


def test_kurulum_betigi_arkada_surec_birakinca_kurulum_biter(tmp_path: Path, torunlu: list[str]) -> None:
    hub = SimpleNamespace(publish=lambda *_: None, register=lambda *_: None)
    svc = SetupService(hub, tmp_path / "data", detect=lambda _t: {"state": "yok", "version": None, "path": None})
    assert _sureli(lambda: svc._exec(torunlu)) == (0, "tamam")


def test_arac_calistirma_arkada_surec_kalinca_biter(torunlu: list[str]) -> None:
    kod, cikti, _ = _sureli(lambda: servis.run_tool(torunlu, timeout=10))
    assert (kod, cikti.split()) == (0, [b"tamam"])


def test_dis_mcp_yoklamasi_arkada_surec_kalinca_biter(tmp_path: Path, torunlu: list[str]) -> None:
    kayit = mcp_dis.DisSunucu(id="d", name="deneme", transport="stdio", command=torunlu[0], args=(torunlu[1],), url="",
                              enabled=True, allowed_tools=(), env_keys=())
    hata = _sureli(lambda: mcp_dis._stdio_probe(kayit, 5.0, 10, tmp_path))
    assert isinstance(hata, mcp_dis.McpDisHatasi) and "geçersiz JSON" in str(hata)


def test_kurulum_isareti_silinemezse_sonuc_yine_bildirilir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Windows'ta virüs tarayıcı işaret dosyasını tutarsa silme PermissionError verir; ekran "kuruluyor"da kalmamalı."""
    yayin: list[Any] = []
    hub = SimpleNamespace(publish=lambda _ad, ileti: yayin.append(ileti), register=lambda *_: None)
    svc = SetupService(hub, tmp_path / "data")
    monkeypatch.setattr(svc, "_install_blocking", lambda _t: ("bitti", "Kuruldu"))
    gercek = Path.unlink

    def tutulan(self: Path, missing_ok: bool = False) -> None:
        if self == svc.marker:
            raise PermissionError(13, "dosya kullanımda")
        gercek(self, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "unlink", tutulan)
    asyncio.run(svc._run("claude"))
    assert svc.busy is None
    assert [y.phase for y in yayin] == ["bitti"]

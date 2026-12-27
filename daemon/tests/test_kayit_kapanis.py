"""Kapatılan terminalin son çıktısı (^C, exit) kaydı yeniden açar: kapanış bitince kayıt yine bitirilmeli."""

import asyncio
from types import SimpleNamespace

import pytest

from masa_daemon.terminal.manager import TerminalManager


@pytest.mark.parametrize(("listede", "beklenen"), [(False, ["bitti:t1"]), (True, [])])
def test_kapanistan_sonra_kayit_bitirilir(listede, beklenen):
    olay: list[str] = []

    async def kapat(force: bool) -> None:
        await asyncio.sleep(0)

    async def run() -> None:
        class Oturum:
            close = staticmethod(kapat)

        term = SimpleNamespace(id="t1", session=Oturum())
        m = SimpleNamespace(_closing_sessions=set(), _closing_tasks=set(), terminals={"t1": term} if listede else {},
                            _record_end=lambda tid: olay.append(f"bitti:{tid}"))
        await TerminalManager._start_close_task(m, term, False)

    asyncio.run(run())
    assert olay == beklenen

"""W2 grup 2: proje kartının vault içi göreli yolu protokolde (Project.card_path) — Obsidian'da aç tam notu açar.

Uç noktalar: Türkçe/boşluklu yol, eski tek dosya kart, kart taşınınca yeni yol, kapalı klasör (her derinlikte),
`..`/mutlak/farklı sürücü, sondaki nokta, denetim karakteri, uzunluk.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from masa_daemon import protocol as p
from masa_daemon.vault.cards import CARD_PATH_MAX, card_rel_path
from masa_daemon.vault.poller import Poller


class _FakeHub:
    def __init__(self) -> None:
        self.events: list[tuple[str, object]] = []

    def publish(self, event: str, data: object) -> None:
        self.events.append((event, data))


def _card(path: Path, cid: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"---\ntype: proje\nid: {cid}\nsensitivity: E2\n---\n# {path.stem}\n", encoding="utf-8")


@pytest.mark.parametrize(("rel", "beklenen"), [
    ("projeler/Masa/Masa.md", "projeler/Masa/Masa"),
    ("projeler/Şef Masası/Şef Masası.md", "projeler/Şef Masası/Şef Masası"),
    ("projeler/Eski Kart.md", "projeler/Eski Kart"),
    ("projeler/ozel-notlar/ozel-notlar.md", "projeler/ozel-notlar/ozel-notlar"),
    ("projeler/A/A.MD", "projeler/A/A"),
])
def test_gecerli_yol(tmp_path: Path, rel: str, beklenen: str) -> None:
    assert card_rel_path(tmp_path, tmp_path.joinpath(*rel.split("/"))) == beklenen


@pytest.mark.parametrize("rel", [
    "ozel/P/P.md", "projeler/ozel/P.md", "projeler/Özel/P/P.md", "projeler/.depolar/P.md", ".Depolar/x/x.md",
    "ozel./P.md", "projeler/a./a.md", "projeler/P/P.txt", "projeler/a\u0007b/x.md",
])
def test_suzgec_reddeder(tmp_path: Path, rel: str) -> None:
    assert card_rel_path(tmp_path, tmp_path.joinpath(*rel.split("/"))) is None


def test_kok_disi_ve_farkli_surucu_ve_uzun(tmp_path: Path) -> None:
    vault = tmp_path / "vault"
    assert card_rel_path(vault, tmp_path / "baska" / "x.md") is None  # ".." ile kök dışı
    assert card_rel_path(vault, Path("Z:/x/x.md") if str(tmp_path)[0].upper() != "Z" else Path("Y:/x.md")) is None
    uzun = vault.joinpath("projeler", "a" * (CARD_PATH_MAX - 10), "b.md")
    assert card_rel_path(vault, uzun) is None


def test_poller_card_path_yayar_ve_tasininca_yeni_yol(tmp_path: Path) -> None:
    vault = tmp_path / "vault"
    eski = vault / "projeler" / "Çay Ocağı" / "Çay Ocağı.md"
    _card(eski, "cay")
    poller = Poller(vault, _FakeHub())
    [proj] = poller.projects()
    assert proj.card_path == "projeler/Çay Ocağı/Çay Ocağı"
    assert poller.detail("cay").project.card_path == "projeler/Çay Ocağı/Çay Ocağı"

    # Kart eski tek dosya düzenine taşındı: eski yol kalmaz, yeni yol yayılır
    yeni = vault / "projeler" / "Çay Ocağı.md"
    shutil.move(str(eski), str(yeni))
    eski.parent.rmdir()
    poller.refresh(publish=False)
    assert [x.card_path for x in poller.projects()] == ["projeler/Çay Ocağı"]


def test_eski_istemci_uyumu_alan_istege_bagli() -> None:
    proj = p.Project(id="x", name="X", workers=[])
    assert proj.card_path is None
    assert "card_path" in p.Project.model_json_schema()["properties"]

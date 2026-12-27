"""U3: Kod klasöründeki git depolarını tarar ve göreli `klasör:` yoluyla standart 5'li proje kartı oluşturur."""

from __future__ import annotations

import datetime
import os
import re
import unicodedata
from pathlib import Path, PureWindowsPath

from .. import protocol as p
from ..vault.cards import note_kind, parse_card, read_note, resolve_card_folder
from ..vault.fs_safety import CLOSED_DIRS, fold_part, safe_name, walk_projeler
from .vault_init import (
    VaultInitError,
    _atomic_write_text,
    _ci_child,
    _is_junction_or_symlink,
    _win_long_str,
    validate_vault_path,
)

MAX_SCAN_DEPTH = 2
_RESERVED_DEVICE_NAMES = frozenset(
    {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}
)
_SKIP_DIRS = frozenset({
    "node_modules", ".venv", "venv", "__pycache__", "target", "dist", "build", ".git", ".hg", ".svn",
})
_TR_MAP = str.maketrans({
    "ç": "c", "Ç": "c", "ğ": "g", "Ğ": "g", "ı": "i", "İ": "i", "I": "i",
    "ö": "o", "Ö": "o", "ş": "s", "Ş": "s", "ü": "u", "Ü": "u",
})


def _slugify(text: str) -> str:
    norm = unicodedata.normalize("NFC", text).translate(_TR_MAP).lower()
    slug = re.sub(r"[^a-z0-9]+", "-", norm).strip("-")
    return slug or "proje"


def _safe_card_name(name: str) -> str:
    clean = unicodedata.normalize("NFC", name).strip()
    clean = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', " ", clean).strip(". ")
    clean = re.sub(r"\s+(?:-\s+)+", "-", clean)  # " - " ek not ayracıdır (`<Ad> - devir.md`): adında geçen kart hiç görünmezdi
    if (not clean or not safe_name(clean) or fold_part(clean) in CLOSED_DIRS
            or clean.split(".")[0].strip().upper() in _RESERVED_DEVICE_NAMES):
        raise VaultInitError(f"Geçersiz proje kartı adı: {name!r}", code="project_card_bad_name", params={"name": str(name)})
    return clean


def _validate_rel_code_path(rel: str) -> str:
    """`klasör:` alanına yazılacak göreli POSIX yolunu doğrular (`..`, sürücü, UNC, kapalı klasör yasak)."""
    norm = unicodedata.normalize("NFC", rel).strip().replace("\\", "/")
    if not norm or "\x00" in norm or norm.startswith("/") or ":" in norm:
        raise VaultInitError(f"Proje göreli yolu geçersiz: {rel!r}", code="project_rel_invalid", params={"path": str(rel)})
    pure = PureWindowsPath(norm)
    if pure.is_absolute() or pure.drive or pure.root:
        raise VaultInitError(f"Proje göreli yolu mutlak olamaz: {rel!r}", code="project_rel_absolute", params={"path": str(rel)})
    parts = [part for part in norm.split("/") if part]
    if not parts or any(part in (".", "..") for part in parts):
        raise VaultInitError(f"Proje göreli yolu geçersiz: {rel!r}", code="project_rel_invalid", params={"path": str(rel)})
    if any(fold_part(part) in CLOSED_DIRS for part in parts):
        raise VaultInitError(f"Proje yolu kapalı klasör içeremez: {rel!r}", code="project_path_closed", params={"path": str(rel)})
    return "/".join(parts)


def _read_default_branch(repo_dir: Path) -> str | None:
    """`.git/HEAD` dosyasından etkin dal adını okur (worktree `.git` dosyasını da destekler)."""
    git_entry = repo_dir / ".git"
    head_file: Path | None = None
    try:
        if git_entry.is_dir() and not _is_junction_or_symlink(git_entry):
            head_file = git_entry / "HEAD"
        elif git_entry.is_file() and not _is_junction_or_symlink(git_entry):
            line = git_entry.read_text(encoding="utf-8", errors="replace").splitlines()[0].strip()
            if line.lower().startswith("gitdir:"):
                raw_dir = line.split(":", 1)[1].strip()
                gd = Path(raw_dir) if Path(raw_dir).is_absolute() else (repo_dir / raw_dir)
                head_file = gd / "HEAD"
        if head_file is None or not head_file.is_file():
            return None
        first = head_file.read_text(encoding="utf-8", errors="replace").strip()
    except (OSError, IndexError):
        return None
    prefix = "ref: refs/heads/"
    if first.startswith(prefix):
        return first[len(prefix):].strip() or None
    return None


def _existing_vault_projects(vault_root: Path | None, code_root: Path) -> tuple[set[str], set[str], set[str]]:
    """Mevcut vault'taki kartlardan `(ids_folded, abs_paths_norm, rel_paths_ci)` kümelerini döner."""
    ids: set[str] = set()
    abs_paths: set[str] = set()
    rel_paths: set[str] = set()
    if vault_root is None or not vault_root.is_dir():
        return ids, abs_paths, rel_paths
    for card_path in walk_projeler(vault_root):
        if note_kind(card_path) != "card":
            continue
        try:
            text = read_note(card_path, vault_root=vault_root)
        except OSError:
            continue
        card = parse_card(card_path, text)
        if card is None:
            continue
        ids.add(fold_part(card.id))
        ids.add(fold_part(card.name))
        if card.folder:
            rel_paths.add(unicodedata.normalize("NFC", card.folder.replace("\\", "/").strip("/")).casefold())
            resolved = resolve_card_folder(card.folder, code_root)
            if resolved is not None:
                abs_paths.add(os.path.normcase(os.path.abspath(str(resolved))))
    return ids, abs_paths, rel_paths


def scan_git_projects(
    code_root: Path | str,
    vault_root: Path | str | None = None,
    *,
    max_depth: int = MAX_SCAN_DEPTH,
) -> list[p.ProjectSuggestion]:
    """`code_root` altında 1..max_depth derinlikteki `.git` içeren depoları öneri listesi olarak döner."""
    root = validate_vault_path(str(code_root), "Kod", must_exist=True)
    v_root = Path(vault_root).resolve() if vault_root not in (None, "") and Path(vault_root).is_dir() else None
    existing_ids, existing_abs, existing_rel = _existing_vault_projects(v_root, root)

    repos: list[Path] = []

    def walk(cur: Path, depth: int) -> None:
        if depth > max_depth:
            return
        try:
            with os.scandir(cur) as it:
                entries = sorted(it, key=lambda e: e.name.casefold())
        except OSError:
            return
        for entry in entries:
            name = entry.name
            if name.startswith(".") or name.casefold() in _SKIP_DIRS or fold_part(name) in CLOSED_DIRS:
                continue
            cand = cur / name
            if _is_junction_or_symlink(cand):
                continue
            try:
                if not entry.is_dir(follow_symlinks=False):
                    continue
            except OSError:
                continue
            git_marker = cand / ".git"
            if os.path.lexists(git_marker) and not _is_junction_or_symlink(git_marker):
                repos.append(cand)
                continue  # Depo bulundu; alt klasörlerine inilmez
            if depth < max_depth:
                walk(cand, depth + 1)

    walk(root, 1)

    used_ids: set[str] = set()
    suggestions: list[p.ProjectSuggestion] = []
    for repo in repos:
        rel = repo.relative_to(root).as_posix()
        base_id = _slugify(repo.name)
        pid = base_id if base_id not in used_ids else _slugify(rel)
        suffix = 2
        while pid in used_ids:
            pid = f"{base_id}-{suffix}"
            suffix += 1
        used_ids.add(pid)

        norm_abs = os.path.normcase(os.path.abspath(str(repo)))
        rel_ci = unicodedata.normalize("NFC", rel).casefold()
        already = (
            fold_part(pid) in existing_ids
            or fold_part(repo.name) in existing_ids
            or norm_abs in existing_abs
            or rel_ci in existing_rel
        )
        suggestions.append(
            p.ProjectSuggestion(
                id=pid,
                name=unicodedata.normalize("NFC", repo.name),
                code_path=repo.as_posix(),
                rel_code_path=rel,
                has_git=True,
                default_branch=_read_default_branch(repo),
                already_in_vault=already,
                selected=not already,
            )
        )
    return suggestions


def _quote_yaml(value: str) -> str:
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


_KLASOR_SATIRI = re.compile(r"^klasör:\s*(.+?)\s*$", re.MULTILINE)


def _card_folder_of(card_dir: Path, card_name: str) -> str | None:
    """Var olan kartın `klasör:` değeri (yoksa/okunamazsa None)."""
    card = _ci_child(card_dir, f"{card_name}.md")
    if card is None:
        return None
    try:
        head = Path(_win_long_str(card)).read_text(encoding="utf-8")[:4000]
    except OSError:
        return None
    m = _KLASOR_SATIRI.search(head)
    return m.group(1).strip().strip("\"'") if m else None


def _free_card_name(proj_dir: Path, card_name: str, rel_code: str, pid: str) -> str:
    """Aynı adlı klasör başka bir depoya (ya da şablon karta) aitse benzersiz kart adı seçer.

    Önce: `code/is/api` ve `code/kisisel/api` ikisi de 'api' adını alıyor, ikinci depo için her dosya
    'zaten var' sayılıp atlanıyor ve kart hiç oluşmuyordu."""
    want = rel_code.replace("\\", "/").casefold()
    adaylar = [card_name, f"{card_name} ({pid})"] + [f"{card_name} {n}" for n in range(2, 50)]
    for aday in dict.fromkeys(adaylar):
        try:
            aday = _safe_card_name(aday)
        except VaultInitError:
            continue
        existing = _ci_child(proj_dir, aday)
        if existing is None:
            return aday
        sahibi = _card_folder_of(existing, aday)
        if sahibi is not None and sahibi.replace("\\", "/").casefold() == want:
            return aday  # aynı deponun kartı: eksik dosyaları tamamlanır, var olanlara dokunulmaz
    raise VaultInitError(f"Proje kartı için boş ad bulunamadı: {card_name}", code="project_card_no_name", params={"name": card_name})


def create_project_cards(
    vault_root: Path | str,
    projects: list[p.ProjectSuggestion],
    *,
    today: str | None = None,
    lang: str = "tr",
) -> list[Path]:
    """Seçilen depolar için standart 5'li proje kartlarını atomik oluşturur (`klasör:` göreli yol yazar).

    Var olan kartların/dosyaların üzerine ASLA yazmaz.
    """
    v_root = validate_vault_path(str(vault_root), "Vault", must_exist=True)
    proj_dir = _ci_child(v_root, "projeler") or (v_root / "projeler")
    if os.path.lexists(proj_dir) and _is_junction_or_symlink(proj_dir):
        raise VaultInitError("Vault içindeki 'projeler' klasörü junction veya sembolik bağ olamaz", code="projeler_junction")
    proj_dir.mkdir(parents=True, exist_ok=True)

    day = today or datetime.date.today().isoformat()
    created: list[Path] = []

    for proj in projects:
        if not proj.selected or proj.already_in_vault:
            continue
        card_name = _safe_card_name(proj.name)
        rel_code = _validate_rel_code_path(proj.rel_code_path)
        pid = _slugify(proj.id or card_name)

        card_name = _free_card_name(proj_dir, card_name, rel_code, pid)
        existing_dir = _ci_child(proj_dir, card_name)
        card_dir = existing_dir if existing_dir is not None else (proj_dir / card_name)
        if os.path.lexists(card_dir) and _is_junction_or_symlink(card_dir):
            raise VaultInitError(f"Proje klasörü junction/symlink olamaz: {card_dir}", code="project_dir_link", params={"path": str(card_dir)})
        card_dir.mkdir(parents=True, exist_ok=True)

        branch = proj.default_branch if proj.default_branch and re.fullmatch(r"[\w./+-]{1,100}", proj.default_branch) else None
        en = lang == "en"
        branch_note = f" (branch: `{branch}`)" if en and branch else f" (dal: `{branch}`)" if branch else ""
        files: list[tuple[str, str]] = [
            (
                f"{card_name}.md",
                (
                    "---\n"
                    "type: proje\n"
                    f"id: {pid}\n"
                    "durum: aktif\n"
                    f"faz: {'Starting' if en else 'Başlangıç'}\n"
                    f"sonraki_eylem: {'Pick the first step' if en else 'İlk adımı belirle'}\n"
                    f"klasör: {_quote_yaml(rel_code)}\n"
                    f"guncelleme: {_quote_yaml(day)}\n"
                    "sensitivity: E0\n"
                    "---\n\n"
                    f"# {card_name}\n\n"
                    f"{'Code folder' if en else 'Kod klasörü'}: `{rel_code}`{branch_note}.\n\n"
                    "## Şu an çalışan\n"
                ),
            ),
            (
                f"{card_name} - devir.md",
                (
                    "---\n"
                    "type: devir\n"
                    "sensitivity: E0\n"
                    f"guncelleme: {_quote_yaml(day)}\n"
                    "---\n\n"
                    f"# {card_name} - devir\n\n"
                    + (
                        "- **Active Goal:** Set the first goal for this session.\n"
                        "- **Last Step:** Project card created by the Purrdesk setup wizard.\n"
                        "- **Next Step:** Open the project in a terminal and start the first step.\n"
                        "- **Open Question:** None.\n"
                        if en else
                        "- **Aktif Hedef:** İlk çalışma hedefini belirle.\n"
                        "- **Son Yapılan Adım:** Purrdesk kurulum sihirbazıyla proje kartı açıldı.\n"
                        "- **Sıradaki Adım:** Projeyi terminalde açıp ilk adımı başlat.\n"
                        "- **Açık Soru:** Yok.\n"
                    )
                ),
            ),
            (
                f"{card_name} - bağlam.md",
                (
                    "---\n"
                    "type: baglam\n"
                    "sensitivity: E0\n"
                    f"guncelleme: {_quote_yaml(day)}\n"
                    "---\n\n"
                    f"# {card_name} - bağlam\n\n"
                    f"{'## What?' if en else '## Ne?'}\n"
                    f"{'Project summary of the `' + rel_code + '` repository.' if en else f'`{rel_code}` deposunun proje özeti.'}\n\n"
                    f"{'## State' if en else '## Durum'}\n"
                    f"- {day}: {'Added by the setup wizard.' if en else 'Kurulum sihirbazıyla eklendi.'}\n"
                ),
            ),
            (
                f"{card_name} - kararlar.md",
                (
                    "---\n"
                    "type: kararlar\n"
                    "sensitivity: E0\n"
                    f"guncelleme: {_quote_yaml(day)}\n"
                    "---\n\n"
                    f"# {card_name} - kararlar\n\n"
                    f"- **{day}:** {'Project card created by the Purrdesk setup wizard.' if en else 'Proje kartı Purrdesk kurulum sihirbazıyla oluşturuldu.'}\n"
                ),
            ),
            (
                f"{card_name} - oturumlar.md",
                (
                    "---\n"
                    "type: oturumlar\n"
                    "sensitivity: E0\n"
                    f"guncelleme: {_quote_yaml(day)}\n"
                    "---\n\n"
                    f"# {card_name} - oturumlar\n\n"
                    f"- **{day} · Purrdesk:** {'Project card created.' if en else 'Proje kartı açıldı.'}\n"
                ),
            ),
        ]

        for filename, content in files:
            existing_file = _ci_child(card_dir, filename)
            if existing_file is not None or os.path.lexists(_win_long_str(card_dir / filename)):
                continue  # Var olan dosyanın üzerine ASLA yazma
            dest = card_dir / filename
            _atomic_write_text(dest, content)
            created.append(dest)

    return created

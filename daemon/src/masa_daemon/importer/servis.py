"""v0.4 P4: Veri Kaynakları Rehberi (13 kaynak TR+EN) ve yerel içe aktarma servisi (`icerial.*`).

Akış:
- `icerial.sources`: 13 kaynak rehberini seçilen dilde (TR/EN) + aktif ham-veri klasörü + vault durumunu döner.
- `icerial.preview`: salt okunur; güvenlik denetimi + ayrıştırma + önizleme üretir. Vault'a ve ham-veri'ye 0 bayt yazar.
- `icerial.commit`: kullanıcı onayıyla ham dosyayı vault dışındaki `<raw_data_dir>/<kaynak>/<tarih>/` altına
  SHA-256 manifestiyle arşivler ve yalnız temiz özet notu `03-kaynaklar/` (E3) veya `ozel/` (E4) altına atomik yazar.
  Yinelenen içe aktarma idempotenttir.
"""

from __future__ import annotations

import asyncio
import datetime
import functools
import hashlib
import json
import logging
import os
from pathlib import Path
from typing import Any

from .. import protocol as p
from ..setup import tanisma, vault_init
from ..ws_control import ControlError
from . import ayristiricilar as parsers
from . import guvenlik as sec

LOG = logging.getLogger("masa.importer")
_GUIDE_PATH = Path(__file__).resolve().parent / "rehber.json"
ALLOWED_LANGS = frozenset({"tr", "en"})


def _normalize_lang(raw: str | None, default: parsers.IcerialLang = "tr") -> parsers.IcerialLang:
    val = (raw or "").strip().lower()
    if not val:
        return default
    if val not in ALLOWED_LANGS:
        raise sec.ImporterError("Desteklenmeyen dil (yalnız tr veya en)")
    return val  # type: ignore[return-value]


@functools.lru_cache(maxsize=2)
def _load_guide_raw() -> list[dict[str, Any]]:
    try:
        doc = json.loads(_GUIDE_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise sec.ImporterError("Veri kaynakları rehberi okunamadı") from exc
    items = doc.get("kaynaklar") if isinstance(doc, dict) else None
    if not isinstance(items, list) or len(items) != 13:
        raise sec.ImporterError("Veri kaynakları rehberi eksik veya bozuk")
    return items


def load_sources(lang: parsers.IcerialLang = "tr") -> list[dict[str, Any]]:
    dil = _normalize_lang(lang)
    out: list[dict[str, Any]] = []
    for item in _load_guide_raw():
        out.append({
            "id": item["id"],
            "name": item["name"][dil],
            "official_url": item["official_url"],
            "secondary_urls": list(item.get("secondary_urls") or []),
            "expected_duration": item["expected_duration"][dil],
            "formats": list(item["formats"]),
            "file_structure": item["file_structure"][dil],
            "best_data": item["best_data"][dil],
            "difficulty": item["difficulty"],
            "steps": list(item["steps"][dil]),
            "privacy_note": item["privacy_note"][dil],
            "has_parser": bool(item["has_parser"]),
            "default_sensitivity": item["default_sensitivity"],
            "default_target_dir": item["default_target_dir"],
        })
    return out


def get_source_meta(source_id: str, lang: parsers.IcerialLang = "tr") -> dict[str, Any]:
    for item in load_sources(lang):
        if item["id"] == source_id:
            return item
    raise sec.ImporterError(f"Bilinmeyen veri kaynağı: {source_id}")


def _resolve_vault_and_raw(
    data_dir: Path,
    config: Any,
    override_raw: str | None = None,
) -> tuple[Path | None, str | None, Path]:
    vault_root, vault_mode, hint_raw = tanisma._resolve_vault(data_dir, config)
    if override_raw and override_raw.strip():
        raw_dir = sec.validate_raw_data_dir(override_raw, vault_root)
    elif hint_raw:
        raw_dir = sec.validate_raw_data_dir(hint_raw, vault_root)
    elif vault_root is not None:
        raw_dir = sec.validate_raw_data_dir(vault_init.default_raw_data_dir(data_dir, vault_root), vault_root)
    else:
        raw_dir = sec.validate_raw_data_dir(data_dir / vault_init.RAW_DATA_DIR_NAME, None)
    return vault_root, vault_mode, raw_dir


def _compute_import_key(
    *,
    source_id: str,
    content_sha256: str,
    selected_sender: str | None,
    selected_chat: str | None,
    include_messages: bool,
    lang: str,
) -> str:
    payload = json.dumps(
        {
            "source_id": source_id,
            "sha256": content_sha256,
            "sender": (selected_sender or "").strip().casefold(),
            "chat": (selected_chat or "").strip().casefold(),
            "include_messages": bool(include_messages),
            "lang": lang,
        },
        sort_keys=True,
        ensure_ascii=False,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:24]


def _target_vault_rel(
    target_dir: str,
    source_id: str,
    content_sha256: str,
    import_key: str,
) -> str:
    return f"{target_dir}/icerial-{source_id}-{content_sha256[:8]}-{import_key[:6]}.md"


def _dispatch_parse(
    *,
    source_meta: dict[str, Any],
    file_path: Path,
    lang: parsers.IcerialLang,
    selected_sender: str | None,
    selected_chat: str | None,
    include_messages: bool,
) -> parsers.ParseOutput:
    sid = source_meta["id"]
    if sid == "bookmarks":
        return parsers.parse_bookmarks(file_path, lang=lang)
    if sid == "youtube":
        return parsers.parse_youtube(file_path, lang=lang)
    if sid == "linkedin":
        return parsers.parse_linkedin(file_path, lang=lang)
    if sid == "telegram":
        return parsers.parse_telegram(
            file_path,
            lang=lang,
            selected_chat=selected_chat,
            include_messages=include_messages,
        )
    if sid == "whatsapp":
        return parsers.parse_whatsapp(
            file_path,
            lang=lang,
            selected_sender=selected_sender,
            include_messages=include_messages,
        )
    return parsers.parse_raw_archive_metadata(
        file_path,
        sid,
        sensitivity=source_meta["default_sensitivity"],
        target_dir=source_meta["default_target_dir"],
        lang=lang,
    )


def get_sources(data_dir: Path, config: Any = None, *, lang: str | None = None) -> dict[str, Any]:
    hint_lang, _, _, _ = tanisma._read_wizard_hints(data_dir)
    use_lang = _normalize_lang(lang, default=hint_lang)
    vault_root, vault_mode, raw_dir = _resolve_vault_and_raw(data_dir, config)
    return {
        "lang": use_lang,
        "sources": load_sources(use_lang),
        "raw_data_dir": raw_dir.as_posix(),
        "vault_ready": vault_root is not None,
        "vault_mode": vault_mode,
    }


def preview_import(
    data_dir: Path,
    config: Any = None,
    *,
    source_id: str,
    file_path: str,
    lang: str | None = None,
    raw_data_dir: str | None = None,
    selected_sender: str | None = None,
    selected_chat: str | None = None,
    include_messages: bool = False,
    today: str | None = None,
) -> dict[str, Any]:
    """Tamamen salt-okunur önizleme: vault'a ve ham-veri klasörüne 0 bayt yazar."""
    hint_lang, _, _, _ = tanisma._read_wizard_hints(data_dir)
    use_lang = _normalize_lang(lang, default=hint_lang)
    source_meta = get_source_meta(source_id, use_lang)
    validated_file = sec.validate_input_file(file_path)
    vault_root, vault_mode, raw_dir = _resolve_vault_and_raw(data_dir, config, override_raw=raw_data_dir)

    content_sha256, file_size = sec.stream_file_sha256_and_size(validated_file)
    parsed = _dispatch_parse(
        source_meta=source_meta,
        file_path=validated_file,
        lang=use_lang,
        selected_sender=selected_sender,
        selected_chat=selected_chat,
        include_messages=include_messages,
    )
    import_key = _compute_import_key(
        source_id=source_id,
        content_sha256=content_sha256,
        selected_sender=selected_sender,
        selected_chat=selected_chat,
        include_messages=include_messages,
        lang=use_lang,
    )
    target_rel = _target_vault_rel(parsed.target_dir, source_id, content_sha256, import_key)
    day = today or datetime.date.today().isoformat()
    raw_hint = (raw_dir / source_id / day / sec.sanitize_filename(validated_file.name)).as_posix()
    md = parsers.render_vault_markdown(
        source_id=source_id,
        source_name=source_meta["name"],
        sensitivity=parsed.sensitivity,
        content_sha256=content_sha256,
        import_key=import_key,
        raw_archive_hint=raw_hint,
        body=parsed.markdown_body,
        lang=use_lang,
        today=day,
    )

    existing = sec.find_existing_import(raw_dir, import_key)
    already_imported = existing is not None
    warnings = list(parsed.warnings)
    if already_imported:
        warnings.append(
            "Bu dosya aynı seçeneklerle daha önce içe aktarılmış (tekrar kaydetmek yinelenen kopya oluşturmaz)."
            if use_lang == "tr"
            else "This file was already imported with the same options (committing again is idempotent)."
        )
    if vault_mode == "taninan_vault":
        warnings.append(
            "Mevcut tanınan vault algılandı: vault'a yazmak için açık onay gerekir (otomatik yazma kapalıdır)."
            if use_lang == "tr"
            else "Existing recognized vault detected: explicit confirmation is required before writing any summary note."
        )

    return {
        "source_id": source_id,
        "lang": use_lang,
        "file_name": sec.sanitize_filename(validated_file.name),
        "file_size_bytes": file_size,
        "content_sha256": content_sha256,
        "has_parser": bool(source_meta["has_parser"]),
        "sensitivity": parsed.sensitivity,
        "allow_external_ai": False,
        "target_vault_rel": target_rel,
        "raw_data_dir": raw_dir.as_posix(),
        "vault_ready": vault_root is not None,
        "vault_mode": vault_mode,
        "already_imported": already_imported,
        "item_count": parsed.item_count,
        "stats": dict(parsed.stats),
        "warnings": warnings,
        "available_senders": [{"id": x.id, "label": x.label, "count": x.count} for x in parsed.available_senders],
        "available_chats": [{"id": x.id, "label": x.label, "count": x.count} for x in parsed.available_chats],
        "markdown_preview": md,
    }


def commit_import(
    data_dir: Path,
    config: Any = None,
    *,
    source_id: str,
    file_path: str,
    lang: str | None = None,
    raw_data_dir: str | None = None,
    selected_sender: str | None = None,
    selected_chat: str | None = None,
    include_messages: bool = False,
    write_to_vault: bool = True,
    confirm_vault_write: bool = False,
    today: str | None = None,
) -> dict[str, Any]:
    """Onaylı içe aktarım: ham dosya yalnız vault dışı `raw_data_dir`'e, özet not atomik vault'a (idempotent)."""
    hint_lang, _, _, _ = tanisma._read_wizard_hints(data_dir)
    use_lang = _normalize_lang(lang, default=hint_lang)
    source_meta = get_source_meta(source_id, use_lang)
    validated_file = sec.validate_input_file(file_path)
    vault_root, vault_mode, raw_dir = _resolve_vault_and_raw(data_dir, config, override_raw=raw_data_dir)

    if write_to_vault and vault_root is not None and vault_mode == "taninan_vault" and not confirm_vault_write:
        raise sec.ImporterError(
            "Tanınan mevcut vault'a yazmak için açık onay (confirm_vault_write) gerekir"
            if use_lang == "tr"
            else "Explicit confirmation (confirm_vault_write) is required to write into an existing recognized vault"
        )

    content_sha256, _ = sec.stream_file_sha256_and_size(validated_file)
    parsed = _dispatch_parse(
        source_meta=source_meta,
        file_path=validated_file,
        lang=use_lang,
        selected_sender=selected_sender,
        selected_chat=selected_chat,
        include_messages=include_messages,
    )
    import_key = _compute_import_key(
        source_id=source_id,
        content_sha256=content_sha256,
        selected_sender=selected_sender,
        selected_chat=selected_chat,
        include_messages=include_messages,
        lang=use_lang,
    )
    target_rel = _target_vault_rel(parsed.target_dir, source_id, content_sha256, import_key)
    day = today or datetime.date.today().isoformat()
    now_iso = datetime.datetime.now(datetime.UTC).isoformat(timespec="seconds")

    # Idempotency denetimi: aynı dosya + aynı seçeneklerle daha önce işlendiyse yinelenen yazım yapma.
    existing = sec.find_existing_import(raw_dir, import_key)
    if existing is not None:
        raw_arch = Path(str(existing.get("archive_path") or ""))
        manifest_p = Path(str(existing.get("manifest_path") or ""))
        raw_exists = os.path.isfile(vault_init._win_long_str(raw_arch))
        vault_note_exists = False
        if write_to_vault and vault_root is not None:
            dest = sec.validate_vault_target(vault_root, target_rel, sensitivity=parsed.sensitivity)
            vault_note_exists = os.path.isfile(vault_init._win_long_str(dest))
        if raw_exists and (not write_to_vault or vault_root is None or vault_note_exists):
            msg = (
                "Already imported with identical options — skipped duplicate write."
                if use_lang == "en"
                else "Aynı seçeneklerle daha önce içe aktarıldığı için yinelenen yazım atlandı."
            )
            return {
                "source_id": source_id,
                "content_sha256": content_sha256,
                "raw_archive_path": raw_arch.as_posix(),
                "manifest_path": manifest_p.as_posix(),
                "raw_copied": False,
                "vault_note_rel": target_rel if vault_note_exists else None,
                "vault_written": False,
                "duplicate": True,
                "sensitivity": parsed.sensitivity,
                "message": msg,
            }

    # Önce vault hedefi (yazılacaksa) doğrulanır; hata olursa ham kopya öncesi durur.
    vault_dest: Path | None = None
    if write_to_vault and vault_root is not None:
        vault_dest = sec.validate_vault_target(vault_root, target_rel, sensitivity=parsed.sensitivity)

    # 1) Ham dosyayı vault dışı `raw_data_dir/<kaynak>/<tarih>/` altına arşivle.
    rec = sec.archive_raw_file(
        validated_file,
        raw_dir,
        source_id,
        day,
        vault_note_rel=target_rel if vault_dest is not None else None,
        import_key=import_key,
        imported_at=now_iso,
    )

    # 2) Yalnız temiz özet notu vault'a atomik yaz (ham dosya asla vault'a girmez).
    # Not zaten varsa dokunulmaz: ham arşiv ya da index silinmiş olsa da kullanıcı notu düzenlemiş olabilir.
    vault_written = False
    written_rel: str | None = None
    note_kept = vault_dest is not None and os.path.lexists(vault_init._win_long_str(vault_dest))
    if note_kept:
        written_rel = target_rel
    elif vault_dest is not None:
        md = parsers.render_vault_markdown(
            source_id=source_id,
            source_name=source_meta["name"],
            sensitivity=parsed.sensitivity,
            content_sha256=content_sha256,
            import_key=import_key,
            raw_archive_hint=rec.raw_archive_path.as_posix(),
            body=parsed.markdown_body,
            lang=use_lang,
            today=day,
        )
        vault_init._atomic_write_text(vault_dest, md)
        vault_written = True
        written_rel = target_rel

    if vault_written:
        msg = (
            f"Raw file archived outside vault and summary saved to {written_rel} ({parsed.sensitivity})."
            if use_lang == "en"
            else f"Ham dosya vault dışına arşivlendi, özet not {written_rel} ({parsed.sensitivity}) konumuna kaydedildi."
        )
    elif note_kept:
        msg = (
            f"Raw file archived outside vault; the existing note {written_rel} was kept unchanged."
            if use_lang == "en"
            else f"Ham dosya vault dışına arşivlendi; var olan {written_rel} notu değiştirilmeden korundu."
        )
    else:
        msg = (
            "Raw file archived outside vault with SHA-256 manifest (no note written to vault)."
            if use_lang == "en"
            else "Ham dosya SHA-256 manifestiyle vault dışına arşivlendi (vault'a not yazılmadı)."
        )

    return {
        "source_id": source_id,
        "content_sha256": content_sha256,
        "raw_archive_path": rec.raw_archive_path.as_posix(),
        "manifest_path": rec.manifest_path.as_posix(),
        "raw_copied": rec.copied,
        "vault_note_rel": written_rel,
        "vault_written": vault_written,
        "duplicate": False,
        "sensitivity": parsed.sensitivity,
        "message": msg,
    }


class ImporterService:
    """`icerial.*` RPC işleyicileri; yazma işlemleri kilit altında ve içerik loglanmadan yürür."""

    def __init__(self, data_dir: Path, config: Any = None) -> None:
        self.data_dir = data_dir
        self.config = config
        self._lock = asyncio.Lock()

    async def cmd_sources(self, params: p.IcerialSourcesParams) -> p.IcerialSourcesResult:
        try:
            data = await asyncio.to_thread(get_sources, self.data_dir, self.config, lang=params.lang)
            return p.IcerialSourcesResult.model_validate(data)
        except sec.ImporterError as exc:
            raise ControlError("bad_request", str(exc)) from None
        except OSError:
            raise ControlError("internal", "Veri kaynakları rehberi okunamadı") from None

    async def cmd_preview(self, params: p.IcerialPreviewParams) -> p.IcerialPreviewResult:
        try:
            data = await asyncio.to_thread(
                preview_import,
                self.data_dir,
                self.config,
                source_id=params.source_id,
                file_path=params.file_path,
                lang=params.lang,
                raw_data_dir=params.raw_data_dir,
                selected_sender=params.selected_sender,
                selected_chat=params.selected_chat,
                include_messages=params.include_messages,
            )
            return p.IcerialPreviewResult.model_validate(data)
        except sec.ImporterError as exc:
            raise ControlError("bad_request", str(exc)) from None
        except OSError:
            LOG.warning("icerial.preview okuma hatası (kaynak=%s)", params.source_id)
            raise ControlError("internal", "Dosya önizlemesi üretilemedi") from None

    async def cmd_commit(self, params: p.IcerialCommitParams) -> p.IcerialCommitResult:
        try:
            async with self._lock:
                data = await asyncio.to_thread(
                    commit_import,
                    self.data_dir,
                    self.config,
                    source_id=params.source_id,
                    file_path=params.file_path,
                    lang=params.lang,
                    raw_data_dir=params.raw_data_dir,
                    selected_sender=params.selected_sender,
                    selected_chat=params.selected_chat,
                    include_messages=params.include_messages,
                    write_to_vault=params.write_to_vault,
                    confirm_vault_write=params.confirm_vault_write,
                )
            return p.IcerialCommitResult.model_validate(data)
        except sec.ImporterError as exc:
            raise ControlError("bad_request", str(exc)) from None
        except OSError:
            LOG.warning("icerial.commit yazım hatası (kaynak=%s)", params.source_id)
            raise ControlError("internal", "İçe aktarma tamamlanamadı") from None


def setup_importer(app: Any) -> ImporterService:
    svc = ImporterService(app.state.config.data_dir, config=app.state.config)
    app.state.importer = svc
    hub = app.state.hub
    hub.register("icerial.sources", svc.cmd_sources)
    hub.register("icerial.preview", svc.cmd_preview)
    hub.register("icerial.commit", svc.cmd_commit)
    return svc

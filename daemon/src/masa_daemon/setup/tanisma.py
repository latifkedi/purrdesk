"""v0.4 P3: Tanışma Sihirbazı soru bankası (TR + EN), taslak kalıcılığı ve atomik vault sentezi.

Güvenlik ve gizlilik sınırları:
- Cevap metinleri ASLA daemon loglarına, hata iletilerine veya activity_events tablosuna yazılmaz.
- Kategori 8 (`hassas_e4: true`) cevapları ASLA özet profil notuna (`Beni tanı.md` / `About me.md`) girmez;
  yalnız `ozel/tanisma-cevaplari.md` (E4, `allow_external_ai: false`) içine atomik yazılır.
- Mevcut `taninan_vault` içinde kullanıcının elle yazdığı profil notu üzerine ASLA yazılmaz.
- Soru başı cevap sınırı 4 KiB UTF-8 bayttır; kontrol ve bidi karakterleri temizlenir.
- Vault'a aktarılmayı bekleyen E4 cevapları `tanisma-durum.json` içinde düz metin tutulmaz: Windows DPAPI
  (yalnız bu Windows kullanıcısı çözebilir) ile şifrelenir; şifrelenemezse diske hiç yazılmaz.
"""

from __future__ import annotations

import base64
import binascii
import contextlib
import datetime
import functools
import json
import logging
import os
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from ..kasa.winapi import DpapiError, dpapi_protect, dpapi_unprotect
from . import vault_init

TanismaLang = Literal["tr", "en"]
TanismaMode = Literal["hizli", "tam"]
TanismaStatus = Literal["baslamadi", "devam_ediyor", "tamamlandi", "reddedildi"]
TanismaQuestionType = Literal["text", "textarea", "single", "multi"]

ALLOWED_LANGS: frozenset[str] = frozenset({"tr", "en"})
ALLOWED_MODES: frozenset[str] = frozenset({"hizli", "tam"})
ALLOWED_STATUSES: frozenset[str] = frozenset({"baslamadi", "devam_ediyor", "tamamlandi", "reddedildi"})
ALLOWED_TYPES: frozenset[str] = frozenset({"text", "textarea", "single", "multi"})

LOG = logging.getLogger("masa")
MAX_ANSWER_BYTES = 4096
PRIVATE_ANSWERS_REL = "ozel/tanisma-cevaplari.md"
TANISMA_PROFILE_MARKER = "<!-- masa-tanisma-profil -->"
_SKELETON_PLACEHOLDERS = (
    "(Tanışma Sihirbazı tamamlandığında",
    "(Populated when you complete the Onboarding Wizard",
)
_DATA_DIR_FILE = Path(__file__).resolve().parent
E4_DPAPI_KEY = "answers_e4_dpapi"
# Çözülemeyen (başka kullanıcı/makine, DPAPI geçici bozuk) eski E4 blokları: silinmez, olduğu gibi taşınır; DPAPI
# sonradan çözebilirse cevaplar geri gelir.
E4_UNREADABLE_KEY = "answers_e4_dpapi_cozulemeyen"
_E4_TAG = b"masa-tanisma-e4-v1:"


class TanismaError(ValueError):
    """Kullanıcıya gösterilebilir güvenli doğrulama hatası (cevap metni içermez)."""


@dataclass(frozen=True)
class CategoryDef:
    id: str
    title: str
    description: str
    hassas_e4: bool


@dataclass(frozen=True)
class QuestionDef:
    id: str
    kategori: str
    tip: TanismaQuestionType
    hizli: bool
    hassas_e4: bool
    soru: str
    ipucu: str
    secenekler: tuple[str, ...]


@dataclass(frozen=True)
class QuestionBank:
    lang: TanismaLang
    categories: tuple[CategoryDef, ...]
    questions: tuple[QuestionDef, ...]
    by_id: dict[str, QuestionDef]
    quick_ids: tuple[str, ...]


def normalize_lang(raw: str | None, default: TanismaLang = "tr") -> TanismaLang:
    val = (raw or "").strip().lower()
    if not val:
        return default
    if val not in ALLOWED_LANGS:
        raise TanismaError("Desteklenmeyen dil (yalnız tr veya en)")
    return val  # type: ignore[return-value]


@functools.lru_cache(maxsize=4)
def load_question_bank(lang: TanismaLang = "tr") -> QuestionBank:
    """TR veya EN 50 soruluk genel soru bankasını okur ve doğrular."""
    dil = normalize_lang(lang)
    path = _DATA_DIR_FILE / f"tanisma_sorulari.{dil}.json"
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise TanismaError(f"Soru seti okunamadı ({dil})") from exc

    cats_raw = raw.get("kategoriler")
    qs_raw = raw.get("sorular")
    if not isinstance(cats_raw, list) or not isinstance(qs_raw, list):
        raise TanismaError(f"Soru seti biçimi geçersiz ({dil})")

    categories: list[CategoryDef] = []
    cat_ids: set[str] = set()
    for item in cats_raw:
        cid = str(item["id"]).strip()
        if not cid or cid in cat_ids:
            raise TanismaError("Yinelenen veya boş kategori kimliği")
        cat_ids.add(cid)
        categories.append(
            CategoryDef(
                id=cid,
                title=str(item["title"]).strip(),
                description=str(item["description"]).strip(),
                hassas_e4=bool(item.get("hassas_e4", False)),
            )
        )

    questions: list[QuestionDef] = []
    by_id: dict[str, QuestionDef] = {}
    for item in qs_raw:
        qid = str(item["id"]).strip()
        kat = str(item["kategori"]).strip()
        tip = str(item["tip"]).strip()
        if not qid or qid in by_id or kat not in cat_ids or tip not in ALLOWED_TYPES:
            raise TanismaError("Soru tanımı geçersiz")
        opts = tuple(str(x).strip() for x in (item.get("secenekler") or []) if str(x).strip())
        q = QuestionDef(
            id=qid,
            kategori=kat,
            tip=tip,  # type: ignore[arg-type]
            hizli=bool(item.get("hizli", False)),
            hassas_e4=bool(item.get("hassas_e4", False)),
            soru=str(item["soru"]).strip(),
            ipucu=str(item.get("ipucu", "")).strip(),
            secenekler=opts,
        )
        questions.append(q)
        by_id[qid] = q

    quick_ids = tuple(q.id for q in questions if q.hizli)
    return QuestionBank(
        lang=dil,
        categories=tuple(categories),
        questions=tuple(questions),
        by_id=by_id,
        quick_ids=quick_ids,
    )


def sanitize_answer(raw: str) -> str:
    """NUL, kontrol ve bidi karakterlerini temizler; 4 KiB UTF-8 sınırına güvenli kırpar."""
    if not isinstance(raw, str):
        raise TanismaError("Cevap metin olmalıdır")
    text = unicodedata.normalize("NFC", raw).replace("\r\n", "\n").replace("\r", "\n")
    out_chars: list[str] = []
    for ch in text:
        if ch == "\n":
            out_chars.append("\n")
            continue
        if ch == "\t":
            out_chars.append(" ")
            continue
        cat = unicodedata.category(ch)
        if cat in ("Cc", "Cf", "Cs"):
            continue
        out_chars.append(ch)
    cleaned = "".join(out_chars).strip()
    encoded = cleaned.encode("utf-8")
    if len(encoded) <= MAX_ANSWER_BYTES:
        return cleaned
    # UTF-8 çok baytlı karakteri bölmeden 4 KiB sınırına kırp.
    clipped = encoded[:MAX_ANSWER_BYTES].decode("utf-8", errors="ignore").rstrip()
    return clipped


def state_file(data_dir: Path) -> Path:
    return data_dir / "kurulum" / "tanisma-durum.json"


def _now_iso() -> str:
    return datetime.datetime.now(datetime.UTC).isoformat(timespec="seconds")


def _default_doc(lang: TanismaLang = "tr") -> dict[str, Any]:
    return {
        "surum": 1,
        "status": "baslamadi",
        "lang": lang,
        "mode": "hizli",
        "current_index": 0,
        "answers": {},
        "skipped": [],
        "vault_synced": False,
        "profile_protected": False,
        "updated_at": None,
        "completed_at": None,
        "dismissed_at": None,
    }


def _read_wizard_hints(data_dir: Path) -> tuple[TanismaLang, str, str | None, str | None]:
    """`durum.json` sihirbaz alanından dil, vault_root, vault_mode ve raw_data_dir ipuçlarını okur."""
    path = data_dir / "kurulum" / "durum.json"
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
        sih = doc.get("sihirbaz") if isinstance(doc, dict) else None
    except (OSError, ValueError):
        return "tr", "", None, None
    if not isinstance(sih, dict):
        return "tr", "", None, None
    raw_lang = str(sih.get("lang") or "tr").strip().lower()
    lang: TanismaLang = "en" if raw_lang == "en" else "tr"
    vault_root = str(sih.get("vault_root") or "").strip()
    vault_mode = sih.get("vault_mode") if isinstance(sih.get("vault_mode"), str) else None
    raw_data = sih.get("raw_data_dir") if isinstance(sih.get("raw_data_dir"), str) else None
    return lang, vault_root, vault_mode, raw_data


def _bozuk_taslagi_sakla(path: Path) -> None:
    """Çözülemeyen taslağı `tanisma-durum.bozuk-<zaman>.json` adıyla kenara alır (cevaplar elle kurtarılabilsin)."""
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    aday, n = path.with_name(f"{path.stem}.bozuk-{stamp}{path.suffix}"), 1
    while os.path.lexists(aday):
        aday, n = path.with_name(f"{path.stem}.bozuk-{stamp}-{n}{path.suffix}"), n + 1
    os.replace(path, aday)
    LOG.warning("tanışma: taslak çözülemedi, kenara alındı: %s", aday.name)


def _read_state_doc(data_dir: Path, *, migrate: bool = False, yazilacak: bool = False) -> dict[str, Any]:
    """Taslağı okur. `migrate`: eski biçimdeki düz metin E4 cevaplarını şifreli biçime yeniden yazar; yalnız
    tanışma kilidi (service `_tanisma_lock`) altındaki çağrılar verir (kilitsiz okuyucu dosyayı yazmasın).
    `yazilacak`: dönen belge dosyanın üzerine yazılacak. Dosya o an okunamıyorsa (virüs tarayıcı, izin) OSError
    yükselir, bozuksa kenara alınır; yoksa boş taslak kullanıcının bütün cevaplarını sessizce silerdi."""
    hint_lang, _, _, _ = _read_wizard_hints(data_dir)
    path = state_file(data_dir)
    if not path.is_file():
        return _default_doc(hint_lang)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except OSError:
        if yazilacak:
            raise
        return _default_doc(hint_lang)
    except ValueError:
        raw = None
    if not isinstance(raw, dict):
        if yazilacak:
            _bozuk_taslagi_sakla(path)
        return _default_doc(hint_lang)

    lang_raw = str(raw.get("lang") or hint_lang).strip().lower()
    lang: TanismaLang = "en" if lang_raw == "en" else "tr"
    bank = load_question_bank(lang)

    status = raw.get("status") if raw.get("status") in ALLOWED_STATUSES else "baslamadi"
    mode = raw.get("mode") if raw.get("mode") in ALLOWED_MODES else "hizli"
    idx_raw = raw.get("current_index", 0)
    idx = int(idx_raw) if isinstance(idx_raw, int) and 0 <= idx_raw <= len(bank.questions) else 0

    answers: dict[str, str] = {}
    e4_ids = {q.id for q in bank.questions if q.hassas_e4}
    legacy_plain_e4 = False
    sources: list[dict[str, Any]] = []
    if isinstance(raw.get("answers"), dict):
        sources.append(raw["answers"])
        legacy_plain_e4 = any(k in e4_ids for k in raw["answers"])
    unreadable: list[str] = []
    blobs = [raw.get(E4_DPAPI_KEY)]
    if isinstance(raw.get(E4_UNREADABLE_KEY), list):
        blobs += raw[E4_UNREADABLE_KEY]
    for blob in blobs:
        got = _decrypt_e4(blob)
        if isinstance(blob, str) and blob and not got and blob not in unreadable:
            unreadable.append(blob)
        sources.append(got)
    for src in sources:
        for qid, val in src.items():
            if isinstance(qid, str) and qid in bank.by_id and isinstance(val, str):
                clean = sanitize_answer(val)
                if clean:
                    answers[qid] = clean

    skipped: list[str] = []
    if isinstance(raw.get("skipped"), list):
        seen: set[str] = set()
        for qid in raw["skipped"]:
            if isinstance(qid, str) and qid in bank.by_id and qid not in answers and qid not in seen:
                seen.add(qid)
                skipped.append(qid)

    doc = {
        "surum": 1,
        "status": status,
        "lang": lang,
        "mode": mode,
        "current_index": idx,
        "answers": answers,
        "skipped": skipped,
        "vault_synced": bool(raw.get("vault_synced", False)),
        "profile_protected": bool(raw.get("profile_protected", False)),
        "updated_at": raw.get("updated_at") if isinstance(raw.get("updated_at"), str) else None,
        "completed_at": raw.get("completed_at") if isinstance(raw.get("completed_at"), str) else None,
        "dismissed_at": raw.get("dismissed_at") if isinstance(raw.get("dismissed_at"), str) else None,
        "e4_uyari": legacy_plain_e4,
        "_e4_cozulemeyen": unreadable,
    }
    if legacy_plain_e4 and migrate:
        # 0.4.1 ve öncesi taslaklar E4 cevaplarını düz metin tutuyordu: şifreli biçime taşınır. DPAPI çalışmazsa
        # dosyaya dokunulmaz (eski cevap silinmez) ve kullanıcı `e4_uyari` ile uyarılır.
        with contextlib.suppress(OSError):
            doc["e4_uyari"] = _write_state_doc(data_dir, doc)
    return doc


def _encrypt_e4(e4: dict[str, str]) -> str | None:
    """E4 cevaplarını DPAPI ile şifreler (base64). Şifreleme yoksa/başarısızsa None: cevap diske düz yazılmaz."""
    if not e4:
        return None
    payload = _E4_TAG + json.dumps(e4, ensure_ascii=False).encode("utf-8")
    try:
        return base64.b64encode(dpapi_protect(payload)).decode("ascii")
    except (DpapiError, OSError, AttributeError):
        return None


def _decrypt_e4(blob: object) -> dict[str, Any]:
    """Şifreli E4 bloğunu çözer; bozuk, başka kullanıcıya ait ya da etiketsiz blok sessizce boş sayılır."""
    if not isinstance(blob, str) or not blob:
        return {}
    try:
        plain = dpapi_unprotect(base64.b64decode(blob, validate=True))
    except (DpapiError, OSError, AttributeError, ValueError, binascii.Error):
        return {}
    if not plain.startswith(_E4_TAG):
        return {}
    try:
        data = json.loads(plain[len(_E4_TAG):].decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _write_state_doc(data_dir: Path, doc: dict[str, Any]) -> bool:
    """Taslağı atomik yazar. E4 (hassas) cevaplar `answers` içine düz metin girmez; DPAPI bloğunda saklanır.

    DPAPI çalışmazsa (blok üretilemezse) yeni E4 cevabı diske yazılmaz, ama diskte zaten duran eski düz metin E4
    cevapları ve eski şifreli blok silinmez (veri kaybı yok). Dönüş: E4 korunamadı (kullanıcı uyarılmalı)."""
    path = state_file(data_dir)
    e4_ids = {q.id for q in load_question_bank(doc.get("lang") or "tr").questions if q.hassas_e4}
    answers = doc.get("answers") or {}
    on_disk = {k: v for k, v in doc.items() if k not in ("e4_uyari", "_e4_cozulemeyen")}
    on_disk["answers"] = {k: v for k, v in answers.items() if k not in e4_ids}
    on_disk.pop(E4_DPAPI_KEY, None)
    on_disk.pop(E4_UNREADABLE_KEY, None)
    unreadable = [b for b in doc.get("_e4_cozulemeyen") or [] if isinstance(b, str) and b]
    if unreadable:
        on_disk[E4_UNREADABLE_KEY] = unreadable  # okunamayan eski blok silinmez, olduğu gibi taşınır
    e4 = {k: v for k, v in answers.items() if k in e4_ids}
    blob = _encrypt_e4(e4)
    if blob is not None:
        on_disk[E4_DPAPI_KEY] = blob
    elif e4:
        old: dict[str, Any] = {}
        with contextlib.suppress(OSError, ValueError):
            loaded = json.loads(path.read_text(encoding="utf-8"))
            old = loaded if isinstance(loaded, dict) else {}
        old_answers = old.get("answers") if isinstance(old.get("answers"), dict) else {}
        # Yalnız kullanıcının DEĞİŞTİRMEDİĞİ eski düz metin E4 korunur; değiştirilen/silinen cevabın eski değeri geri
        # getirilmez (düzenleme sessizce eskiye dönmesin). Yeni değer düz metin yazılamaz: e4_uyari ile bildirilir.
        on_disk["answers"].update({k: v for k, v in old_answers.items()
                                   if k in e4_ids and isinstance(v, str) and answers.get(k) == v})
        if isinstance(old.get(E4_DPAPI_KEY), str):
            on_disk[E4_DPAPI_KEY] = old[E4_DPAPI_KEY]
        LOG.warning("tanışma: E4 cevapları şifrelenemedi (DPAPI); yeni E4 cevabı diske yazılmadı, eskiler korundu")
    text = json.dumps(on_disk, ensure_ascii=False, indent=2) + "\n"
    vault_init._atomic_write_text(path, text)
    return blob is None and bool(e4)


def has_pending_sync(data_dir: Path) -> bool:
    """Tamamlanmış ama henüz hiçbir vault'a aktarılmamış tanışma cevabı var mı (metin döndürmez)."""
    if not state_file(data_dir).is_file():
        return False
    doc = _read_state_doc(data_dir)
    return doc["status"] == "tamamlandi" and not doc["vault_synced"] and bool(doc["answers"])


def _resolve_vault(
    data_dir: Path, config: Any = None, *, taninmayani_atla: bool = False
) -> tuple[Path | None, str | None, str | None]:
    """Kullanılabilir yerel vault kökünü (varsa), kipini ve ham veri klasörünü döner.

    `taninmayani_atla`: Tanışma yazımı için tanınmayan dolu klasör (başkasının notları) aday sayılmaz."""
    _, hint_vault, hint_mode, hint_raw = _read_wizard_hints(data_dir)
    candidates: list[str] = []
    if hint_vault:
        candidates.append(hint_vault)
    if config is not None and getattr(config, "vault_root", None) is not None:
        candidates.append(str(config.vault_root))

    for cand in candidates:
        try:
            validated = vault_init.validate_vault_path(cand, "Vault", must_exist=True)
        except vault_init.VaultInitError:
            continue
        try:
            actual = vault_init.inspect_vault(validated).mode
        except vault_init.VaultInitError:
            actual = None
        if taninmayani_atla and actual == "taninmayan_dolu":
            # Tanınmayan dolu klasöre yazmak yasak (vault_init kuralı): profil ve E4 cevapları oraya gitmez,
            # cevaplar yerelde kalır ve vault seçilince aktarılır.
            continue
        mode = hint_mode if hint_mode is not None else actual
        raw_dir = hint_raw or vault_init.default_raw_data_dir(data_dir, validated).as_posix()
        return validated, mode, raw_dir
    return None, None, None


def _format_answer_lines(answer: str) -> list[str]:
    """Çok satırlı cevabı temiz Markdown madde alt satırlarına çevirir; YAML ayırıcısı enjekte etmez."""
    lines = [ln.rstrip() for ln in answer.split("\n")]
    non_empty = [ln for ln in lines if ln.strip()]
    if not non_empty:
        return []
    if len(non_empty) == 1:
        return [non_empty[0]]
    return [f"  {ln}" if ln.strip() else "" for ln in non_empty]


def render_profile_markdown(
    answers: dict[str, str],
    lang: TanismaLang = "tr",
    *,
    today: str | None = None,
    vault_root: Path | None = None,
    raw_data_dir: str | None = None,
) -> str:
    """E3 profil notu (`Beni tanı.md` / `About me.md`) sentezler. `hassas_e4: true` sorular ASLA girmez."""
    dil = normalize_lang(lang)
    bank = load_question_bank(dil)
    day = today or datetime.date.today().isoformat()

    raw_name = answers.get("q01_hitap", "")
    display_name = vault_init._clean_user_name(raw_name, dil)

    # Sıkı E4 süzgeci: yalnız `hassas_e4 == False` cevaplar profile girebilir.
    safe_answers = {
        q.id: sanitize_answer(answers[q.id])
        for q in bank.questions
        if not q.hassas_e4 and q.id in answers and sanitize_answer(answers[q.id])
    }
    status_val = "canonical" if safe_answers else "draft"

    vault_str = vault_root.as_posix() if vault_root is not None else ("(henüz seçilmedi)" if dil == "tr" else "(not selected yet)")
    raw_str = raw_data_dir or (
        vault_init.default_raw_data_dir(None, vault_root).as_posix()
        if vault_root is not None
        else ("(henüz seçilmedi)" if dil == "tr" else "(not selected yet)")
    )

    if dil == "en":
        lines = [
            "---",
            "type: profil",
            "tags: [sistem]",
            f"status: {status_val}",
            "sensitivity: E3",
            "allow_external_ai: false",
            f'guncelleme: "{day}"',
            "---",
            f"# About me ({display_name})",
            TANISMA_PROFILE_MARKER,
            "",
            "> Short user profile. Protected by default as **E3** with `allow_external_ai: false` — never sent to external AI services without explicit opt-in. Sensitive answers belong in `ozel/tanisma-cevaplari.md` (E4), never here.",
            "> You can update or complete this anytime via Settings → Onboarding Wizard.",
            "",
        ]
    else:
        lines = [
            "---",
            "type: profil",
            "tags: [sistem]",
            f"status: {status_val}",
            "sensitivity: E3",
            "allow_external_ai: false",
            f'guncelleme: "{day}"',
            "---",
            f"# Beni tanı ({display_name})",
            TANISMA_PROFILE_MARKER,
            "",
            "> Kısa kullanıcı profili. Varsayılan olarak **E3** ve `allow_external_ai: false` ile korunur; dış yapay zekâ hizmetlerine izinsiz gönderilmez. Hassas cevaplar bu dosyada değil `ozel/tanisma-cevaplari.md` (E4) altında saklanır.",
            "> İstediğin zaman Ayarlar → Tanışma Sihirbazı üzerinden güncelleyebilir veya tamamlayabilirsin.",
            "",
        ]

    if not safe_answers:
        if dil == "en":
            lines.extend([
                "## Identity & Language",
                f"- Name / Preferred form of address: {display_name}",
                "- Language: en",
                "- Communication tone: Short, clear, and direct.",
                "",
                "## Working Style & Preferences",
                "- (No questions answered yet — open Settings → Onboarding Wizard anytime to fill in your preferences.)",
                "",
                "## Technical Environment",
                f"- Vault: `{vault_str}`",
                f"- Raw data folder (outside vault): `{raw_str}`",
                "",
                "Links: [[MAP]] · [[Index]] · [[Now]]",
                "",
            ])
        else:
            lines.extend([
                "## Kimlik ve Dil",
                f"- Hitap: {display_name}",
                "- Dil: tr",
                "- İletişim tonu: Kısa, net ve doğrudan.",
                "",
                "## Çalışma Tarzı ve Tercihler",
                "- (Henüz soru yanıtlanmadı — istediğin zaman Ayarlar → Tanışma Sihirbazı üzerinden doldurabilirsin.)",
                "",
                "## Teknik Ortam",
                f"- Vault: `{vault_str}`",
                f"- Ham veri klasörü (vault dışı): `{raw_str}`",
                "",
                "Bağlantılar: [[HARİTA]] · [[Dizin]] · [[Şimdi]]",
                "",
            ])
        return "\n".join(lines)

    for cat in bank.categories:
        if cat.hassas_e4:
            continue
        cat_qs = [q for q in bank.questions if q.kategori == cat.id and not q.hassas_e4 and q.id in safe_answers]
        if not cat_qs and cat.id != "projeler_teknik":
            continue
        lines.append(f"## {cat.title}")
        for q in cat_qs:
            formatted = _format_answer_lines(safe_answers[q.id])
            if len(formatted) == 1:
                lines.append(f"- **{q.soru}** {formatted[0]}")
            else:
                lines.append(f"- **{q.soru}**")
                lines.extend(formatted)
        if cat.id == "projeler_teknik":
            if dil == "en":
                lines.append(f"- **Vault:** `{vault_str}`")
                lines.append(f"- **Raw data folder (outside vault):** `{raw_str}`")
            else:
                lines.append(f"- **Vault:** `{vault_str}`")
                lines.append(f"- **Ham veri klasörü (vault dışı):** `{raw_str}`")
        lines.append("")

    lines.append("Links: [[MAP]] · [[Index]] · [[Now]]" if dil == "en" else "Bağlantılar: [[HARİTA]] · [[Dizin]] · [[Şimdi]]")
    lines.append("")
    return "\n".join(lines)


def render_private_markdown(
    answers: dict[str, str],
    lang: TanismaLang = "tr",
    *,
    today: str | None = None,
) -> str:
    """E4 tam/hassas cevap dökümü (`ozel/tanisma-cevaplari.md`). Varsayılan E4, `allow_external_ai: false`."""
    dil = normalize_lang(lang)
    bank = load_question_bank(dil)
    day = today or datetime.date.today().isoformat()
    clean_answers = {
        q.id: sanitize_answer(answers[q.id])
        for q in bank.questions
        if q.id in answers and sanitize_answer(answers[q.id])
    }

    if dil == "en":
        lines = [
            "---",
            "type: ozel-not",
            "tags: [sistem]",
            "status: canonical",
            "sensitivity: E4",
            "allow_external_ai: false",
            f'guncelleme: "{day}"',
            "---",
            "# Onboarding Answers (Private · E4)",
            "",
            "> Full local record of your Onboarding Wizard answers, including optional sensitive context (Category 8).",
            "> Protected as **E4** with `allow_external_ai: false`: stays strictly local and closed to external AI tools.",
            "",
        ]
    else:
        lines = [
            "---",
            "type: ozel-not",
            "tags: [sistem]",
            "status: canonical",
            "sensitivity: E4",
            "allow_external_ai: false",
            f'guncelleme: "{day}"',
            "---",
            "# Tanışma Cevapları (Özel · E4)",
            "",
            "> Tanışma Sihirbazı cevaplarının tam yerel kaydı (isteğe bağlı hassas Kategori 8 dahil).",
            "> **E4** ve `allow_external_ai: false` ile korunur: yalnızca yerel makinede kalır, dış yapay zekâya kapalıdır.",
            "",
        ]

    for cat in bank.categories:
        cat_qs = [q for q in bank.questions if q.kategori == cat.id and q.id in clean_answers]
        if not cat_qs:
            continue
        suffix = " (E4)" if cat.hassas_e4 else ""
        lines.append(f"## {cat.title}{suffix}")
        for q in cat_qs:
            formatted = _format_answer_lines(clean_answers[q.id])
            if len(formatted) == 1:
                lines.append(f"- **{q.soru}** {formatted[0]}")
            else:
                lines.append(f"- **{q.soru}**")
                lines.extend(formatted)
        lines.append("")

    return "\n".join(lines)


def _check_safe_target(vault_root: Path, rel_posix: str) -> Path:
    """Hedef alt yol ve üst zincirde symlink/junction/hardlink olmadığını doğrular."""
    parts = [p for p in rel_posix.split("/") if p]
    cur = vault_root
    for part in parts[:-1]:
        cur = cur / part
        if os.path.lexists(vault_init._win_long_str(cur)) and vault_init._is_junction_or_symlink(cur):
            raise TanismaError("Vault alt klasörü sembolik bağ veya junction olamaz")
    dest = vault_root / Path(*parts)
    dest_win = vault_init._win_long_str(dest)
    if os.path.lexists(dest_win):
        if vault_init._is_junction_or_symlink(dest):
            raise TanismaError("Hedef not sembolik bağ veya junction olamaz")
        try:
            st = os.lstat(dest_win)
            if st.st_nlink > 1:
                raise TanismaError("Hedef not hardlink olamaz")
        except OSError as exc:
            raise TanismaError("Hedef not denetlenemedi") from exc
    return dest


def _can_overwrite_existing_profile(existing: Path, vault_mode: str | None) -> bool:
    """Mevcut profil notu yalnız Masa tarafından üretilmiş veya dokunulmamış başlangıç şablonuysa güncellenebilir."""
    _ = vault_mode
    try:
        content = Path(vault_init._win_long_str(existing)).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):  # UTF-8 olmayan not Masa'nın değildir: korunur, akış çökmez
        return False
    if TANISMA_PROFILE_MARKER in content:
        return True
    return any(ph in content for ph in _SKELETON_PLACEHOLDERS)


def _backup_existing_private(vault_root: Path, target: Path) -> None:
    """Mevcut `ozel/tanisma-cevaplari.md` varsa üzerine yazmadan önce tarihli yedeğini alır."""
    src = vault_init._win_long_str(target)
    if not os.path.lexists(src):
        return
    try:
        content = Path(src).read_bytes()  # bayt bayt: UTF-8 dışı kaydedilmiş not da yedeklenir
    except OSError as exc:
        raise TanismaError("Mevcut özel cevap dosyası yedeklenemedi") from exc
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    stem = Path(PRIVATE_ANSWERS_REL).stem
    rel_dir = Path(PRIVATE_ANSWERS_REL).parent.as_posix()
    for n in range(100):
        suffix = "" if n == 0 else f"-{n}"
        rel = f"{rel_dir}/{stem}.{stamp}{suffix}.md"
        backup = _check_safe_target(vault_root, rel)
        if not os.path.lexists(vault_init._win_long_str(backup)):
            vault_init._atomic_write_bytes(backup, content)
            return
    raise TanismaError("Özel cevap yedeği için boş ad bulunamadı")


def _backup_existing_profile(vault_root: Path, existing: Path, new_content: str) -> None:
    """Profil notu üzerine yazılmadan önce, içerik yeni metinden farklıysa `09-arsiv/` altına tarihli yedek alır.

    Üzerine yazma izni işarete ya da şablon satırına bakar; o satır kullanıcıyı notu elle düzenlemeye çağırdığı için
    elle yapılan değişiklik sihirbaz yeniden çalışınca yedeksiz kayboluyordu."""
    src = vault_init._win_long_str(existing)
    try:
        content = Path(src).read_text(encoding="utf-8")
    except OSError as exc:
        raise TanismaError("Mevcut profil notu yedeklenemedi") from exc
    if content == new_content:
        return
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    for n in range(100):
        suffix = "" if n == 0 else f"-{n}"
        rel = f"09-arsiv/{existing.stem} (yedek {stamp}{suffix}).md"
        backup = _check_safe_target(vault_root, rel)
        if not os.path.lexists(vault_init._win_long_str(backup)):
            vault_init._atomic_write_text(backup, content)
            return
    raise TanismaError("Profil yedeği için boş ad bulunamadı")


def _strip_e4_answers(doc: dict[str, Any], bank: QuestionBank) -> None:
    """Vault'a yazıldıktan sonra E4 (hassas) cevapları yerel taslaktan siler; durum/ilerleme kalır."""
    e4_ids = {q.id for q in bank.questions if q.hassas_e4}
    doc["answers"] = {k: v for k, v in doc["answers"].items() if k not in e4_ids}


def _write_answers_to_vault(
    vault_root: Path,
    answers: dict[str, str],
    lang: TanismaLang,
    *,
    vault_mode: str | None = None,
    raw_data_dir: str | None = None,
    today: str | None = None,
) -> tuple[bool, bool, bool, str]:
    """Cevapları vault'a atomik yazar: `(profile_written, private_written, profile_protected, profile_preview)`."""
    profile_preview = render_profile_markdown(
        answers, lang, today=today, vault_root=vault_root, raw_data_dir=raw_data_dir
    )
    profile_rel = vault_init.profile_note_rel(lang)
    existing = vault_init.find_profile_note(vault_root)

    profile_written = False
    profile_protected = False
    if existing is not None and not _can_overwrite_existing_profile(existing, vault_mode):
        profile_protected = True
    else:
        target_profile = existing if (existing is not None and existing.name == Path(profile_rel).name) else _check_safe_target(vault_root, profile_rel)
        if existing is not None:
            _check_safe_target(vault_root, existing.relative_to(vault_root).as_posix())
            _backup_existing_profile(vault_root, existing, profile_preview)
        vault_init._atomic_write_text(target_profile, profile_preview)
        profile_written = True

    private_written = False
    if answers:
        private_md = render_private_markdown(answers, lang, today=today)
        target_private = _check_safe_target(vault_root, PRIVATE_ANSWERS_REL)
        _backup_existing_private(vault_root, target_private)
        vault_init._atomic_write_text(target_private, private_md)
        private_written = True

    return profile_written, private_written, profile_protected, profile_preview


def _validate_updates(
    bank: QuestionBank,
    answers: dict[str, str] | None,
    skipped: list[str] | None,
) -> tuple[dict[str, str] | None, list[str] | None]:
    clean_answers: dict[str, str] | None = None
    if answers is not None:
        clean_answers = {}
        for qid, val in answers.items():
            if qid not in bank.by_id:
                raise TanismaError(f"Bilinmeyen soru kimliği: {qid}")
            clean_answers[qid] = sanitize_answer(val)
    clean_skipped: list[str] | None = None
    if skipped is not None:
        clean_skipped = []
        seen: set[str] = set()
        for qid in skipped:
            if qid not in bank.by_id:
                raise TanismaError(f"Bilinmeyen soru kimliği: {qid}")
            if qid not in seen:
                seen.add(qid)
                clean_skipped.append(qid)
    return clean_answers, clean_skipped


def _build_state_dict(
    doc: dict[str, Any],
    bank: QuestionBank,
    *,
    vault_root: Path | None,
) -> dict[str, Any]:
    lang = bank.lang
    return {
        "status": doc["status"],
        "lang": lang,
        "mode": doc["mode"],
        "current_index": doc["current_index"],
        "answers": dict(doc["answers"]),
        "skipped": list(doc["skipped"]),
        "answered_count": len(doc["answers"]),
        "total_count": len(bank.questions),
        "quick_count": len(bank.quick_ids),
        "vault_ready": vault_root is not None,
        "vault_synced": bool(doc.get("vault_synced", False)),
        "profile_rel_path": vault_init.profile_note_rel(lang),
        "private_rel_path": PRIVATE_ANSWERS_REL,
        "profile_protected": bool(doc.get("profile_protected", False)),
        "updated_at": doc.get("updated_at"),
        "completed_at": doc.get("completed_at"),
        "dismissed_at": doc.get("dismissed_at"),
        "e4_uyari": bool(doc.get("e4_uyari", False)),
    }


def get_tanisma(data_dir: Path, config: Any = None, *, lang: str | None = None) -> dict[str, Any]:
    doc = _read_state_doc(data_dir, migrate=True)  # service._tanisma_lock altında çağrılır
    use_lang = normalize_lang(lang, default=doc["lang"])
    bank = load_question_bank(use_lang)
    vault_root, _, raw_data_dir = _resolve_vault(data_dir, config, taninmayani_atla=True)
    preview = render_profile_markdown(doc["answers"], use_lang, vault_root=vault_root, raw_data_dir=raw_data_dir)
    return {
        "state": _build_state_dict(doc, bank, vault_root=vault_root),
        "categories": [
            {"id": c.id, "title": c.title, "description": c.description, "hassas_e4": c.hassas_e4}
            for c in bank.categories
        ],
        "questions": [
            {
                "id": q.id,
                "kategori": q.kategori,
                "tip": q.tip,
                "hizli": q.hizli,
                "hassas_e4": q.hassas_e4,
                "soru": q.soru,
                "ipucu": q.ipucu,
                "secenekler": list(q.secenekler),
            }
            for q in bank.questions
        ],
        "profile_preview": preview,
    }


def save_draft(
    data_dir: Path,
    config: Any = None,
    *,
    lang: str | None = None,
    mode: str | None = None,
    current_index: int | None = None,
    answers: dict[str, str] | None = None,
    skipped: list[str] | None = None,
) -> dict[str, Any]:
    doc = _read_state_doc(data_dir, yazilacak=True)
    use_lang = normalize_lang(lang, default=doc["lang"])
    bank = load_question_bank(use_lang)
    doc["lang"] = use_lang

    if mode is not None:
        if mode not in ALLOWED_MODES:
            raise TanismaError("Geçersiz tanışma kipi")
        doc["mode"] = mode

    if current_index is not None:
        if not isinstance(current_index, int) or not (0 <= current_index <= len(bank.questions)):
            raise TanismaError("Geçersiz soru sırası")
        doc["current_index"] = current_index

    clean_answers, clean_skipped = _validate_updates(bank, answers, skipped)
    if clean_answers is not None:
        merged = dict(doc["answers"])
        for qid, val in clean_answers.items():
            if val:
                merged[qid] = val
            else:
                merged.pop(qid, None)
        doc["answers"] = merged
        doc["vault_synced"] = False

    if clean_skipped is not None:
        doc["skipped"] = [qid for qid in clean_skipped if qid not in doc["answers"]]
    else:
        doc["skipped"] = [qid for qid in doc["skipped"] if qid not in doc["answers"]]

    if doc["status"] in ("baslamadi", "reddedildi"):
        doc["status"] = "devam_ediyor"
    doc["updated_at"] = _now_iso()
    doc["e4_uyari"] = _write_state_doc(data_dir, doc)

    vault_root, _, raw_data_dir = _resolve_vault(data_dir, config, taninmayani_atla=True)
    preview = render_profile_markdown(doc["answers"], use_lang, vault_root=vault_root, raw_data_dir=raw_data_dir)
    return {
        "state": _build_state_dict(doc, bank, vault_root=vault_root),
        "profile_preview": preview,
    }


def finish_tanisma(
    data_dir: Path,
    config: Any = None,
    *,
    lang: str | None = None,
    mode: str | None = None,
    answers: dict[str, str] | None = None,
    skipped: list[str] | None = None,
    today: str | None = None,
) -> dict[str, Any]:
    doc = _read_state_doc(data_dir, yazilacak=True)
    use_lang = normalize_lang(lang, default=doc["lang"])
    bank = load_question_bank(use_lang)
    doc["lang"] = use_lang
    if mode is not None:
        if mode not in ALLOWED_MODES:
            raise TanismaError("Geçersiz tanışma kipi")
        doc["mode"] = mode

    clean_answers, clean_skipped = _validate_updates(bank, answers, skipped)
    if clean_answers is not None:
        merged = dict(doc["answers"])
        for qid, val in clean_answers.items():
            if val:
                merged[qid] = val
            else:
                merged.pop(qid, None)
        doc["answers"] = merged
    if clean_skipped is not None:
        doc["skipped"] = [qid for qid in clean_skipped if qid not in doc["answers"]]

    vault_root, vault_mode, raw_data_dir = _resolve_vault(data_dir, config, taninmayani_atla=True)
    now = _now_iso()
    doc["status"] = "tamamlandi"
    doc["updated_at"] = now
    doc["completed_at"] = now

    if vault_root is None:
        doc["vault_synced"] = False
        doc["profile_protected"] = False
        _write_state_doc(data_dir, doc)
        preview = render_profile_markdown(doc["answers"], use_lang, today=today)
        msg = (
            "Answers saved locally. They will be transferred once a vault folder is selected."
            if use_lang == "en"
            else "Cevapların yerel olarak kaydedildi. Bir vault klasörü seçildiğinde aktarılacak."
        )
        return {
            "state": _build_state_dict(doc, bank, vault_root=None),
            "profile_written": False,
            "private_written": False,
            "profile_protected": False,
            "profile_preview": preview,
            "message": msg,
        }

    profile_written, private_written, profile_protected, preview = _write_answers_to_vault(
        vault_root,
        doc["answers"],
        use_lang,
        vault_mode=vault_mode,
        raw_data_dir=raw_data_dir,
        today=today,
    )
    doc["vault_synced"] = True
    doc["profile_protected"] = profile_protected
    _strip_e4_answers(doc, bank)
    _write_state_doc(data_dir, doc)

    if profile_protected:
        msg = (
            "Your existing manual profile note was preserved untouched; answers were written to ozel/tanisma-cevaplari.md (E4)."
            if use_lang == "en"
            else "Mevcut profil notun korundu (üzerine yazılmadı); cevapların yalnız ozel/tanisma-cevaplari.md (E4) dosyasına yazıldı."
        )
    else:
        msg = (
            f"Saved locally to {vault_init.profile_note_rel(use_lang)} (E3)."
            if use_lang == "en"
            else f"Yerel vault'taki {vault_init.profile_note_rel(use_lang)} (E3) dosyasına kaydedildi."
        )

    return {
        "state": _build_state_dict(doc, bank, vault_root=vault_root),
        "profile_written": profile_written,
        "private_written": private_written,
        "profile_protected": profile_protected,
        "profile_preview": preview,
        "message": msg,
    }


def dismiss_tanisma(data_dir: Path, config: Any = None, *, reason: str | None = None) -> dict[str, Any]:
    _ = reason  # İleride P5 akışında genişletilebilir; cevap/neden loglanmaz.
    doc = _read_state_doc(data_dir, yazilacak=True)
    bank = load_question_bank(doc["lang"])
    now = _now_iso()
    doc["status"] = "reddedildi"
    doc["updated_at"] = now
    doc["dismissed_at"] = now
    _write_state_doc(data_dir, doc)
    vault_root, _, _ = _resolve_vault(data_dir, config, taninmayani_atla=True)
    return {"state": _build_state_dict(doc, bank, vault_root=vault_root)}


def sync_pending_to_vault(
    data_dir: Path,
    vault_root: Path,
    *,
    vault_mode: str | None = None,
    raw_data_dir: str | None = None,
) -> bool:
    """Vault seçilmeden önce tamamlanan yerel tanışma taslağı varsa yeni vault'a aktarır."""
    path = state_file(data_dir)
    if not path.is_file():
        return False
    doc = _read_state_doc(data_dir)
    if doc["status"] != "tamamlandi" or doc["vault_synced"]:
        return False
    _, _, profile_protected, _ = _write_answers_to_vault(
        vault_root,
        doc["answers"],
        doc["lang"],
        vault_mode=vault_mode,
        raw_data_dir=raw_data_dir,
    )
    doc["vault_synced"] = True
    doc["profile_protected"] = profile_protected
    doc["updated_at"] = _now_iso()
    _strip_e4_answers(doc, load_question_bank(doc["lang"]))
    _write_state_doc(data_dir, doc)
    return True

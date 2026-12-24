"""W2-H kasa servisi: kilit durumu, boşta kilitlenme, yanlış parola gecikmesi, site onayı, panoya kopyalama.

Ajan şifreyi görmez: hiçbir komut yanıtı, olay, log ya da hata metni şifre/not/TOTP taşımaz. Şifre yalnız
daemon içinde çözülür ve doğrudan Windows panosuna yazılır (pano geçmişi/bulut dışı), süre dolunca silinir.
Salt-okuma (MCP) token'ı yalnız `kasa.status` ve `kasa.lookup` (kayıt var/yok + site adı) çağırabilir.

Denetim 1 K1: tam token tek başına yetmez. Onay, kopyalama, hatırlanan kilitle açma, ayar, silme ve kurulum
Masa kabuğunun (Tauri) yalnız kullanıcı hareketinden sonra isimli borudan aldığı tek kullanımlık onay belirtecini
ister (`onay.py`). Diskteki token'ı okuyan terminal ajanı bu komutları sorusuz yürütemez.

Anahtar bellekte `bytearray` tutulur, kilitlenince sıfırlanır. Çözülen içerik işlem boyunca yaşar, saklanmaz.
"""

from __future__ import annotations

import contextlib
import errno
import hmac
import json
import logging
import os
import secrets
import threading
import time
from collections import deque
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from .. import protocol as p
from ..ws_control import ControlError
from . import alan_adi, crypto, importer
from .onay import GrantStore
from .winapi import Clipboard, ClipboardError, DpapiError, dpapi_protect, dpapi_unprotect

LOG = logging.getLogger("masa.kasa")

FILE_NAME = "kasa.masakasa"
REMEMBER_NAME = "kasa.dpapi"
ATTEMPTS_NAME = "kasa.denemeler"
LOCK_NAME = "kasa.kilit"
GENERATION_NAME = "kasa.nesil"  # denetim 1 D2: bilinen son içerik nesli (geri alma uyarısı)
CLIP_PENDING_NAME = "kasa.pano"  # denetim 1 O3: daemon çökse de sonraki açılışta pano silinsin
CLIP_RETRY_S = (1, 2, 4, 8, 15, 30)  # denetim 1 O3: pano silinemezse yeniden deneme aralıkları
DEFAULT_SETTINGS = {"idle_minutes": 15, "clipboard_seconds": 20}
FREE_ATTEMPTS = 2  # yazım hatası için ilk iki yanlış gecikmesiz
MAX_DELAY_S = 300
FILE_LOCK_WAIT_S = 5.0
FILL_REQ_LIMIT_PER_MIN = 6
FILL_REQ_WINDOW_S = 60.0


def parse_page_origin(page_url: str) -> tuple[bool, str | None, str | None]:
    """URL'den (is_https, normalize_host, registrable_host) döner; geçersiz veya userinfo'luysa (False, None, None)."""
    from ..browser import normalize_host

    if not isinstance(page_url, str):
        return False, None, None
    raw = page_url.strip()
    if not raw or any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in raw):
        return False, None, None
    try:
        parts = urlsplit(raw)
    except ValueError:
        return False, None, None
    scheme = parts.scheme.lower()
    if scheme not in ("http", "https") or not parts.hostname:
        return False, None, None
    if parts.username is not None or parts.password is not None or "@" in parts.netloc:
        return False, None, None
    host = normalize_host(parts.hostname)
    if not host:
        return False, None, None
    return scheme == "https", host, alan_adi.registrable(host)


def verify_fill_origin(page_url: str, entry_host: str) -> tuple[str, str]:
    """H2: şifre doldurma için https + kanonik ASCII/punycode eTLD+1 eşleşmesini doğrular."""
    from ..browser import is_ip_host, normalize_host

    is_https, page_host, page_reg = parse_page_origin(page_url)
    if not page_host:
        raise ControlError("bad_request", "sayfa adresi geçersiz")
    if not is_https:
        raise ControlError("bad_request", "güvensiz bağlantı (http): şifre yalnızca https sayfalarında doldurulur")
    if page_reg is None:
        raise ControlError("bad_request", "sayfa alan adı genel sonek; doldurma reddedildi")
    if not entry_host:
        raise ControlError("bad_request", "bu kayıtta site alanı tanımlı değil")
    entry_norm = normalize_host(entry_host)
    if not entry_norm:
        raise ControlError("bad_request", "kayıt site alanı geçersiz")
    if is_ip_host(page_host) or is_ip_host(entry_norm):
        if page_host != entry_norm:
            raise ControlError("forbidden_path", "kayıt IP adresi sayfa adresiyle eşleşmiyor")
        return page_host, page_reg
    entry_reg = alan_adi.registrable(entry_norm)
    if entry_reg is None or entry_reg != page_reg:
        raise ControlError("forbidden_path", "kayıt alan adı açık sayfayla eşleşmiyor")
    return page_host, page_reg


def retry_delay_s(fails: int) -> int:
    return 0 if fails <= FREE_ATTEMPTS else min(MAX_DELAY_S, 2 ** (fails - FREE_ATTEMPTS))


def _ms() -> int:
    return int(time.time() * 1000)


def site_of(entry: dict[str, Any]) -> str:
    return entry.get("host") or f"kayit:{entry.get('id', '')}"


def _host_match(entry_host: str, query_reg: str) -> bool:
    """Denetim 1 O1: kayıt edilebilir alan (eTLD+1) tam eşleşmesi; 'com' gibi sorgular hiçbir şeyle eşleşmez."""
    from ..browser import normalize_host

    if not entry_host:
        return False
    norm = normalize_host(entry_host)
    return bool(norm) and alan_adi.registrable(norm) == query_reg


def _entry_hosts(entry: dict[str, Any]) -> list[str]:
    hosts: list[str] = []
    for h in entry.get("hosts") or []:
        if isinstance(h, str) and h and h not in hosts:
            hosts.append(h)
    primary = entry.get("host")
    if isinstance(primary, str) and primary and primary not in hosts:
        hosts.insert(0, primary)
    return hosts


def _entry_matches_reg(entry: dict[str, Any], query_reg: str) -> bool:
    return any(_host_match(h, query_reg) for h in _entry_hosts(entry))


def _kdf_target(overrides: dict[str, int]) -> tuple[int, int, int]:
    return (overrides.get("t") or crypto.DEFAULT_KDF["t"], overrides.get("m_kib") or crypto.DEFAULT_KDF["m_kib"],
            overrides.get("p") or crypto.DEFAULT_KDF["p"])


class KasaService:
    def __init__(self, data_dir: Path, *, clipboard: Callable[[], Clipboard] | None = None,
                 kdf: dict[str, int] | None = None, publish: Callable[[p.KasaStatus], None] | None = None,
                 protect: Callable[[bytes], bytes] = dpapi_protect,
                 unprotect: Callable[[bytes], bytes] = dpapi_unprotect,
                 grants: GrantStore | None = None,
                 publish_fill: Callable[[p.KasaFillPrompt], None] | None = None,
                 get_open_tab: Callable[[str | None], dict[str, Any] | None] | None = None) -> None:
        self.dir = Path(data_dir) / "kasa"
        self.path = self.dir / FILE_NAME
        self.remember_path = self.dir / REMEMBER_NAME
        self.attempts_path = self.dir / ATTEMPTS_NAME
        self.generation_path = self.dir / GENERATION_NAME
        self.clip_pending_path = self.dir / CLIP_PENDING_NAME
        self.grants = grants or GrantStore()
        self._clipboard_factory = clipboard
        self._clipboard: Clipboard | None = None
        self._kdf_overrides = kdf or {}
        self.publish = publish or (lambda _s: None)
        self.publish_fill = publish_fill or (lambda _pr: None)
        self.get_open_tab = get_open_tab or (lambda _pid: None)
        self._protect, self._unprotect = protect, unprotect
        self._lock = threading.RLock()
        self._fill_req_times: deque[float] = deque()
        self._key: bytearray | None = None
        self._kdf: crypto.KdfParams | None = None
        self._settings: dict[str, Any] = dict(DEFAULT_SETTINGS)
        self._last_activity = 0.0
        self._timer: threading.Timer | None = None
        self._clip_timer: threading.Timer | None = None
        self._clip_seq: int | None = None
        self._clip_retry = 0
        self._generation = 0
        self._rollback = False
        self._main_corrupt = False
        self._recovered = False
        self._count: int | None = None
        self._last_import: str | None = None
        self.monotonic = time.monotonic
        self.wall = time.time

    # ---------------------------------------------------------------- durum

    def _attempts(self) -> tuple[int, float]:
        try:
            obj = json.loads(self.attempts_path.read_text(encoding="utf-8"))
            fails, nxt = int(obj.get("fails", 0)), float(obj.get("next_try_at", 0))
        except (OSError, ValueError, TypeError, AttributeError):
            return 0, 0.0
        en_gec = self.wall() + retry_delay_s(fails)
        if nxt > en_gec:  # saat geri alınmış: bekleme bu saate göre baştan başlar, kasa günlerce kilitli kalmaz
            self._save_attempts(fails)
            nxt = en_gec
        return fails, nxt

    def _save_attempts(self, fails: int) -> None:
        nxt = self.wall() + retry_delay_s(fails) if fails else 0.0
        try:
            if fails == 0:
                self.attempts_path.unlink(missing_ok=True)
            else:
                crypto.atomic_write(self.attempts_path, json.dumps({"fails": fails, "next_try_at": nxt}).encode(),
                                    backup_current=False)
        except OSError:
            LOG.warning("kasa: deneme sayacı yazılamadı")

    def _idle_s(self) -> int:
        return int(self._settings.get("idle_minutes", 15)) * 60

    def status(self, _params: Any = None) -> p.KasaStatus:
        with self._lock:
            self._expire_if_idle()
            _fails, nxt = self._attempts()
            retry = max(0, int((nxt - self.wall()) * 1000))
            unlocked = self._key is not None
            locks_at = None
            if unlocked:
                left = self._idle_s() - (self.monotonic() - self._last_activity)
                locks_at = _ms() + max(0, int(left * 1000))
            return p.KasaStatus(
                exists=self.path.exists() or crypto.backup_path(self.path).exists(),
                unlocked=unlocked, entry_count=self._count if unlocked else None,
                remembered=self.remember_path.exists(),
                idle_minutes=int(self._settings.get("idle_minutes", 15)),
                clipboard_seconds=int(self._settings.get("clipboard_seconds", 20)),
                locks_at=locks_at, retry_after_ms=retry, recovered=self._recovered and unlocked,
                rollback=self._rollback and unlocked,
                source_pending=self._last_import is not None)

    def _emit(self) -> None:
        try:
            self.publish(self.status())
        except Exception:  # olay hatası kasayı bozmasın; içerik loglanmaz
            LOG.exception("kasa durumu yayınlanamadı")

    # ---------------------------------------------------------------- kilit

    def _touch(self) -> None:
        self._last_activity = self.monotonic()
        self._arm_timer(self._idle_s())

    def _arm_timer(self, delay: float) -> None:
        if self._timer is not None:
            self._timer.cancel()
        t = threading.Timer(max(0.5, delay), self._on_timer)
        t.daemon = True
        self._timer = t
        t.start()

    def _on_timer(self) -> None:
        with self._lock:
            if self._key is None:
                return
            left = self._idle_s() - (self.monotonic() - self._last_activity)
            if left > 0:
                self._arm_timer(left)
                return
        self.lock(reason="boşta")

    def _expire_if_idle(self) -> None:
        if self._key is not None and self.monotonic() - self._last_activity >= self._idle_s():
            self._lock_locked("boşta")

    def _lock_locked(self, reason: str) -> None:
        crypto.wipe(self._key)
        self._key = None
        self._count = None
        self._recovered = False
        self._rollback = False
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None
        self._clear_clipboard_now()
        LOG.info("kasa kilitlendi (%s)", reason)

    def lock(self, _params: Any = None, *, reason: str = "kullanıcı") -> p.KasaStatus:
        with self._lock:
            was = self._key is not None
            self._lock_locked(reason)
        if was:
            self._emit()
        return self.status()

    def _need_grant(self, action: str, target: str, grant: str | None) -> None:
        """Denetim 1 K1: kabuktan (kullanıcı hareketiyle) alınmış tek kullanımlık onay belirteci."""
        if not self.grants.consume(action, target, grant):
            raise ControlError("confirm_required",
                               "bu işlem Purrdesk penceresinde kullanıcı onayı ister (ajan ya da betik yapamaz)")

    def _require_unlocked(self) -> bytearray:
        self._expire_if_idle()
        if self._key is None:
            raise ControlError("locked", "kasa kilitli")
        return self._key

    # ---------------------------------------------------------------- dosya

    @contextlib.contextmanager
    def _file_lock(self) -> Iterator[None]:
        """Süreçler arası yazma kilidi (iki daemon/araç aynı kasaya aynı anda yazmasın)."""
        import msvcrt

        self.dir.mkdir(parents=True, exist_ok=True)
        fd = os.open(self.dir / LOCK_NAME, os.O_RDWR | os.O_CREAT, 0o600)
        deadline = self.monotonic() + FILE_LOCK_WAIT_S
        try:
            while True:
                try:
                    msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                    break
                except OSError:
                    if self.monotonic() > deadline:
                        raise ControlError("busy", "kasa başka bir işlemde; biraz sonra tekrar deneyin") from None
                    time.sleep(0.05)
            try:
                yield
            finally:
                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
        finally:
            os.close(fd)

    def _read_env(self, path: Path) -> crypto.Envelope:
        try:
            raw = path.read_bytes()
        except FileNotFoundError:
            raise crypto.KasaFormatError("kasa dosyası yok") from None
        except OSError as e:
            if _disk_hasari(e):
                raise crypto.KasaFormatError("kasa dosyası okunamadı") from None
            # Başka süreç (yedekleme, virüs tarayıcı) dosyayı tutuyor: bozuk sayılıp eski yedek üstüne YAZILMAZ
            raise _okunamiyor() from None
        return crypto.parse(raw)

    def _load(self) -> dict[str, Any]:
        """Açıkken güncel içeriği diskten okur (başka süreç yazmış olabilir); anahtar tutmazsa kilitler."""
        key = self._require_unlocked()
        src = crypto.backup_path(self.path) if self._main_corrupt else self.path
        try:
            env = self._read_env(src)
            if self._kdf is None or env.kdf.salt != self._kdf.salt:
                raise crypto.KasaAuthError("anahtar değişti")
            data = crypto.decrypt(env, key)
        except crypto.KasaAuthError:
            self._lock_locked("dosya değişti")
            raise ControlError("locked", "kasa başka yerde değişti (parola değişmiş olabilir); yeniden açın") from None
        except crypto.KasaFormatError as e:
            raise ControlError("corrupt", f"kasa dosyası bozuk: {e}") from None
        self._settings = {**DEFAULT_SETTINGS, **env.settings}
        payload = _payload(data)
        if _generation(payload) < self._generation:
            self._rollback = True  # açıkken dosya daha eski bir kopyayla değiştirildi
            LOG.warning("kasa: dosya bilinen son nesilden eski (geri alınmış olabilir)")
        return payload

    def _store(self, payload: dict[str, Any]) -> None:
        key = self._require_unlocked()
        assert self._kdf is not None
        gen = max(_generation(payload), self._generation) + 1
        blob = crypto.encrypt({**payload, "generation": gen}, key, self._kdf, self._settings)
        if len(blob) > crypto.MAX_FILE_BYTES:  # denetim 1 O2: açılamayacak dosya yazılmaz, son yazım kaybolmaz
            raise ControlError("limit_reached", f"kasa en çok {crypto.MAX_FILE_BYTES // (1024 * 1024)} MB olabilir; "
                                                "bu değişiklik kaydedilmedi")
        try:
            crypto.atomic_write(self.path, blob, backup_current=not self._main_corrupt)
        except OSError:
            raise ControlError("internal", "kasa dosyası yazılamadı") from None
        payload["generation"] = gen
        self._main_corrupt = False
        self._count = len(payload["entries"])
        self._set_generation(gen)

    def _known_generation(self) -> int:
        try:
            return int(json.loads(self.generation_path.read_text(encoding="utf-8")).get("generation", 0))
        except (OSError, ValueError, TypeError, AttributeError):
            return 0

    def _set_generation(self, gen: int) -> None:
        self._generation = gen
        if gen > self._known_generation():
            try:
                crypto.atomic_write(self.generation_path, json.dumps({"generation": gen}).encode(), backup_current=False)
            except OSError:
                LOG.warning("kasa: nesil kaydı yazılamadı")

    def _mutate(self, fn: Callable[[dict[str, Any]], Any]) -> Any:
        with self._lock, self._file_lock():
            payload = self._load()
            result = fn(payload)
            self._store(payload)
            self._touch()
            return result

    def _read(self) -> dict[str, Any]:
        with self._lock:
            payload = self._load()
            self._count = len(payload["entries"])
            self._touch()
            return payload

    # ---------------------------------------------------------------- kurulum / açma

    def setup(self, params: p.KasaSetupParams) -> p.KasaStatus:
        with self._lock, self._file_lock():
            if self.path.exists() or crypto.backup_path(self.path).exists():
                raise ControlError("bad_request", "kasa zaten kurulu")
            # K1: ajan kullanıcıdan önce kendi bildiği parolayla kasa kuramasın
            self._need_grant("setup", "", params.grant)
            kdf = crypto.KdfParams.new(**self._kdf_overrides)
            try:
                key = crypto.derive_key(params.password, kdf)
            except ValueError as e:
                raise ControlError("bad_request", str(e)) from None
            self._lock_locked("yeniden kurulum")
            self._key, self._kdf, self._last_activity = key, kdf, self.monotonic()
            self._settings = {**DEFAULT_SETTINGS, "idle_minutes": params.idle_minutes}
            self._main_corrupt = False
            self._generation = 0
            self.generation_path.unlink(missing_ok=True)
            self._store({"entries": [], "approvals": {}, "created": _ms()})
            self._touch()
            LOG.info("kasa kuruldu")
        self._emit()
        return self.status()

    def _open_with(self, password: str) -> tuple[bytearray, crypto.Envelope, dict[str, Any], bool]:
        """(anahtar, zarf, içerik, yedekten_mi). Yanlış parola: KasaAuthError; açılamayan bozuk dosya: ControlError."""
        main_err: Exception | None = None
        tried: dict[bytes, bytearray] = {}
        try:
            env = self._read_env(self.path)
            key = crypto.derive_key(password, env.kdf)
            tried[env.kdf.salt] = key
            try:
                return key, env, crypto.decrypt(env, key), False
            except crypto.KasaAuthError as e:
                main_err = e
        except crypto.KasaFormatError as e:
            main_err = e
        bak = crypto.backup_path(self.path)
        try:
            benv = self._read_env(bak)
        except (crypto.KasaFormatError, ControlError) as e:
            for k in tried.values():
                crypto.wipe(k)
            if isinstance(main_err, crypto.KasaAuthError):
                raise main_err from None
            if isinstance(e, ControlError):
                raise
            raise ControlError("corrupt", "kasa dosyası bozuk ve sağlam yedek yok") from None
        key = tried.get(benv.kdf.salt) or crypto.derive_key(password, benv.kdf)
        try:
            data = crypto.decrypt(benv, key)
        except crypto.KasaAuthError:
            for k in {id(v): v for v in [*tried.values(), key]}.values():
                crypto.wipe(k)
            raise
        for salt, k in tried.items():
            if k is not key:
                crypto.wipe(k)
        LOG.warning("kasa: ana dosya açılamadı, yedekten açıldı")
        return key, benv, data, True

    def _check_wait(self) -> int:
        fails, nxt = self._attempts()
        wait = nxt - self.wall()
        if wait > 0:
            raise ControlError("busy", f"çok fazla yanlış deneme: {int(wait) + 1} sn sonra tekrar deneyin")
        return fails

    def _wrong_password(self, fails: int, msg: str = "parola yanlış") -> ControlError:
        fails += 1
        self._save_attempts(fails)
        LOG.warning("kasa: yanlış parola (%d. deneme)", fails)
        delay = retry_delay_s(fails)
        return ControlError("unauthorized", msg + (f"; {delay} sn bekleyin" if delay else ""))

    def unlock(self, params: p.KasaUnlockParams) -> p.KasaStatus:
        with self._lock:
            if not (self.path.exists() or crypto.backup_path(self.path).exists()):
                raise ControlError("not_found", "kasa kurulu değil")
            fails = self._check_wait()
            try:
                key, env, data, from_backup = self._open_with(params.password)
            except ValueError as e:  # parola biçimi (uzunluk/karakter): deneme sayılmaz
                raise ControlError("bad_request", str(e)) from None
            except crypto.KasaAuthError:
                raise self._wrong_password(fails) from None
            self._save_attempts(0)
            self._lock_locked("yeniden açma")
            self._key, self._kdf, self._last_activity = key, env.kdf, self.monotonic()
            self._settings = {**DEFAULT_SETTINGS, **env.settings}
            self._main_corrupt = from_backup
            self._recovered = from_backup
            payload = _payload(data)
            del data
            self._count = len(payload["entries"])
            self._opened_generation(payload)
            target = _kdf_target(self._kdf_overrides)
            weak = env.kdf.weaker_than(*target)
            if weak:  # D3: zayıf (ya da düşürülmüş) KDF başlığı açılışta güncel parametreyle yeniden şifrelenir
                new_kdf = crypto.KdfParams.new(*target)
                new_key = crypto.derive_key(params.password, new_kdf)
                crypto.wipe(self._key)
                self._key, self._kdf = new_key, new_kdf
                key = new_key
                LOG.info("kasa: zayıf KDF parametresi güncellendi")
            if from_backup or weak:
                with self._file_lock():
                    self._store(payload)  # bozuk ana dosya sağlam yedekten yeniden yazılır (yedeğe dokunmadan)
                    if weak:
                        self._store(payload)  # yedek de yeni parametreyle
                self._recovered = from_backup
            self._touch()
            if params.remember:
                self._remember(self._key, self._kdf.salt)  # KDF yükseltildiyse yeni anahtar + yeni tuz
            LOG.info("kasa açıldı")
        self._emit()
        return self.status()

    def _remember(self, key: bytearray, salt: bytes) -> None:
        try:
            blob = self._protect(bytes(salt) + bytes(key))
            crypto.atomic_write(self.remember_path, blob, backup_current=False)
        except (DpapiError, OSError):
            raise ControlError("internal", "bu PC'de hatırlama kaydedilemedi (DPAPI)") from None

    def _opened_generation(self, payload: dict[str, Any]) -> None:
        """D2: açılan içerik bu PC'de bilinen son nesilden eskiyse geri alınmış olabilir: arayüz uyarır."""
        gen, known = _generation(payload), self._known_generation()
        self._generation = max(gen, known)
        self._rollback = gen < known
        if self._rollback:
            LOG.warning("kasa: açılan dosya bilinen son nesilden eski (geri alınmış ya da yedekten)")

    def unlock_remembered(self, params: p.KasaGrantParams) -> p.KasaStatus:
        with self._lock:
            self._need_grant("unlock_remembered", "", params.grant)  # K1/Y1: hatırlanan kilit de kullanıcı hareketi ister
            try:
                raw = bytearray(self._unprotect(self.remember_path.read_bytes()))
            except FileNotFoundError:
                raise ControlError("not_found", "bu PC'de hatırlanan kilit yok") from None
            except OSError:  # geçici okuma hatası: hatırlanan kilit silinmez
                raise _okunamiyor() from None
            except DpapiError:
                self.remember_path.unlink(missing_ok=True)
                raise ControlError("unauthorized", "hatırlanan kilit bu kullanıcıda/PC'de açılamadı; parolayla açın") from None
            salt, key = bytes(raw[:crypto.SALT_LEN]), bytearray(raw[crypto.SALT_LEN:])
            crypto.wipe(raw)
            try:
                env = self._read_env(self.path)
                if env.kdf.salt != salt or len(key) != crypto.KEY_LEN:
                    raise crypto.KasaAuthError("eski")
                data = crypto.decrypt(env, key)
            except ControlError:
                crypto.wipe(key)
                raise
            except (crypto.KasaAuthError, crypto.KasaFormatError):
                crypto.wipe(key)
                self.remember_path.unlink(missing_ok=True)
                raise ControlError("unauthorized", "hatırlanan kilit geçersiz (parola değişmiş ya da dosya bozuk); parolayla açın") from None
            self._lock_locked("yeniden açma")
            self._key, self._kdf, self._last_activity = key, env.kdf, self.monotonic()
            self._settings = {**DEFAULT_SETTINGS, **env.settings}
            self._main_corrupt = False
            payload = _payload(data)
            del data
            self._count = len(payload["entries"])
            self._opened_generation(payload)
            self._touch()
        self._emit()
        return self.status()

    def forget_device(self, _params: Any = None) -> p.KasaStatus:
        with self._lock:
            self.remember_path.unlink(missing_ok=True)
        self._emit()
        return self.status()

    def change_password(self, params: p.KasaChangePasswordParams) -> p.KasaStatus:
        with self._lock:
            key = self._require_unlocked()
            assert self._kdf is not None
            fails = self._check_wait()  # D1: eski parola denemesi de açma ile aynı sayaç/gecikmeye tabi
            try:
                old = crypto.derive_key(params.old_password, self._kdf)
                new_kdf = crypto.KdfParams.new(**self._kdf_overrides)
                new_key = crypto.derive_key(params.new_password, new_kdf)
            except ValueError as e:
                raise ControlError("bad_request", str(e)) from None
            same = hmac.compare_digest(bytes(old), bytes(key))
            crypto.wipe(old)
            if not same:
                crypto.wipe(new_key)
                raise self._wrong_password(fails, "mevcut parola yanlış")
            self._save_attempts(0)
            with self._file_lock():
                payload = self._load()
                crypto.wipe(self._key)
                self._key, self._kdf, self._last_activity = new_key, new_kdf, self.monotonic()
                self._store(payload)
                self._store(payload)  # yedek de yeni parolayla: eski parola eski yedeği açamasın
            self.remember_path.unlink(missing_ok=True)
            self._touch()
            LOG.info("kasa parolası değişti")
        self._emit()
        return self.status()

    def settings(self, params: p.KasaSettingsParams) -> p.KasaStatus:
        self._require_unlocked()
        self._need_grant("settings", settings_target(params.idle_minutes, params.clipboard_seconds), params.grant)

        def apply(_payload: dict[str, Any]) -> None:
            if params.idle_minutes is not None:
                self._settings["idle_minutes"] = params.idle_minutes
            if params.clipboard_seconds is not None:
                self._settings["clipboard_seconds"] = params.clipboard_seconds
        self._mutate(apply)
        self._emit()
        return self.status()

    # ---------------------------------------------------------------- kayıtlar

    def list(self, params: p.KasaListParams) -> p.KasaEntryList:
        """O4: kayıt dizini (ad, site, kullanıcı adı) yalnız kabuk belirteciyle; ajan/MCP yolu `lookup` (meta)."""
        self._require_unlocked()
        self._need_grant("list", "", params.grant)
        payload = self._read()
        q = params.query.strip().casefold()
        approvals = payload["approvals"]
        out = []
        for e in payload["entries"]:
            if q and q not in e.get("name", "").casefold() and q not in (e.get("host") or "") \
                    and q not in e.get("username", "").casefold():
                continue
            site = site_of(e)
            out.append(p.KasaEntry(
                id=e["id"], name=e.get("name", ""), host=e.get("host") or "", username=e.get("username", ""),
                folder=e.get("folder", ""), site=site, approved=site in approvals,
                has_totp=bool(e.get("totp")), has_notes=bool(e.get("notes")),
                url_count=len(e.get("urls") or ([] if not e.get("url") else [e["url"]])),
                custom_field_count=len(e.get("custom_fields") or []),
                source=e.get("source", ""),
                updated_at=int(e.get("updated", 0))))
        out.sort(key=lambda x: (x.name.casefold(), x.username.casefold()))
        return p.KasaEntryList(
            entries=out[:params.limit], total=len(out),
            approvals=[p.KasaApproval(site=s, approved_at=int(t)) for s, t in sorted(approvals.items())])

    def lookup(self, params: p.KasaLookupParams) -> p.KasaLookupResult:
        """Ajan için meta: kilitliyse bilinmez. Boşta sayacını uzatmaz (ajan kasayı açık tutamasın)."""
        from ..browser import normalize_host

        host = normalize_host(params.host)
        if not host:
            raise ControlError("bad_request", "geçersiz alan adı")
        reg = alan_adi.registrable(host)
        if reg is None:  # O1: 'com', 'com.tr' gibi genel sonekle kasanın dizini sayılamasın
            raise ControlError("bad_request", "alan adı çok genel (ör. ornek.com biçiminde tam site adı verin)")
        with self._lock:
            self._expire_if_idle()
            if self._key is None:
                return p.KasaLookupResult(locked=True, exists=None, names=[])
            payload = self._load()
        names = sorted({e.get("name", "") for e in payload["entries"] if _entry_matches_reg(e, reg)})
        return p.KasaLookupResult(locked=False, exists=bool(names), names=names[:20])

    def has_entry_for_host(self, raw_host: str) -> bool:
        """Sayfa paylaşım koruması: kasa açıksa bu eTLD+1 için kayıt var mı (boşta sayacını uzatmaz)."""
        from ..browser import normalize_host

        host = normalize_host(raw_host)
        if not host:
            return False
        reg = alan_adi.registrable(host)
        if reg is None:
            return False
        with self._lock:
            self._expire_if_idle()
            if self._key is None:
                return False
            try:
                payload = self._load()
            except ControlError:
                return False
        return any(_entry_matches_reg(e, reg) for e in payload["entries"])

    def _matching_entries(self, payload: dict[str, Any], page_host: str, reg: str) -> list[tuple[bool, dict[str, Any]]]:
        from ..browser import is_ip_host, normalize_host

        matches: list[tuple[bool, dict[str, Any]]] = []
        ip_mode = is_ip_host(page_host)
        for e in payload["entries"]:
            entry_hosts = [nh for h in _entry_hosts(e) if (nh := normalize_host(h))]
            if not entry_hosts:
                continue
            if ip_mode:
                matched = [eh for eh in entry_hosts if eh == page_host]
            else:
                matched = [eh for eh in entry_hosts if alan_adi.registrable(eh) == reg]
            if not matched:
                continue
            matches.append((page_host in matched, e))
        matches.sort(key=lambda pair: (not pair[0], (pair[1].get("name") or "").casefold(),
                                       (pair[1].get("username") or "").casefold()))
        return matches

    def fill_candidates(self, params: p.KasaFillCandidatesParams) -> p.KasaFillCandidatesResult:
        """UI için (tam token): açık sayfanın site adayları (şifre/TOTP/not hariç, boşta sayacını uzatmaz)."""
        is_https, page_host, reg = parse_page_origin(params.url)
        if not page_host or reg is None:
            return p.KasaFillCandidatesResult(locked=self._key is None, https=is_https, has_entry=False,
                                              registrable_host=None, candidates=[])
        with self._lock:
            self._expire_if_idle()
            if self._key is None:
                return p.KasaFillCandidatesResult(locked=True, https=is_https, has_entry=False,
                                                  registrable_host=reg, candidates=[])
            payload = self._load()
        matches = self._matching_entries(payload, page_host, reg)
        has_entry = bool(matches)
        if not is_https:
            return p.KasaFillCandidatesResult(locked=False, https=False, has_entry=has_entry,
                                              registrable_host=reg, candidates=[])
        cands = [
            p.KasaFillCandidate(
                id=e["id"], name=e.get("name", ""), username=e.get("username", ""),
                host=e.get("host") or "", site=site_of(e), exact_host=exact,
            )
            for exact, e in matches[:20]
        ]
        return p.KasaFillCandidatesResult(locked=False, https=True, has_entry=has_entry,
                                          registrable_host=reg, candidates=cands)

    def fill_request(self, params: p.KasaFillRequestParams) -> p.KasaFillRequestResult:
        """H2 ajan doldurma isteği (read_token / MCP): hız sınırlı, yalnız meta döner, boşta sayacını uzatmaz."""
        now_m = self.monotonic()
        with self._lock:
            while self._fill_req_times and now_m - self._fill_req_times[0] >= FILL_REQ_WINDOW_S:
                self._fill_req_times.popleft()
            if len(self._fill_req_times) >= FILL_REQ_LIMIT_PER_MIN:
                raise ControlError("busy", "çok fazla doldurma isteği; biraz sonra tekrar deneyin")
            self._fill_req_times.append(now_m)
            self._expire_if_idle()
            if self._key is None:
                return p.KasaFillRequestResult(status="locked")
            tab = self.get_open_tab(params.page_id)
            if not tab or not tab.get("url"):
                return p.KasaFillRequestResult(status="no_https_page")
            is_https, page_host, reg = parse_page_origin(str(tab["url"]))
            if not is_https or not page_host or reg is None:
                return p.KasaFillRequestResult(status="no_https_page", page_id=str(tab["page_id"]))
            payload = self._load()
        matches = self._matching_entries(payload, page_host, reg)
        q = params.query.strip().casefold()
        if q:
            matches = [
                (ex, e) for ex, e in matches
                if q in (e.get("name") or "").casefold() or q in (e.get("host") or "").casefold()
            ]
        if not matches:
            return p.KasaFillRequestResult(status="no_match", page_id=str(tab["page_id"]), site=reg)
        _exact, best = matches[0]
        prompt = p.KasaFillPrompt(
            request_id=secrets.token_hex(8),
            page_id=str(tab["page_id"]),
            entry_id=best["id"],
            entry_name=best.get("name", ""),
            username=best.get("username", ""),
            entry_host=best.get("host") or "",
            site=site_of(best),
            page_host=page_host,
        )
        try:
            self.publish_fill(prompt)
        except Exception:  # noqa: BLE001
            LOG.exception("kasa doldurma istemi yayınlanamadı")
        return p.KasaFillRequestResult(
            status="pending_user_confirm", page_id=prompt.page_id, site=prompt.site, entry_name=prompt.entry_name,
        )

    def fill_secret_for_shell(self, entry_id: str, page_url: str) -> dict[str, str]:
        """H2: yalnız doğrulanmış masa.exe kabuğuna isimli borudan kimlik bilgisi döner (WS/MCP'ye asla gitmez)."""
        with self._lock:
            self._require_unlocked()
            payload = self._load()
            entry = self._find(payload, entry_id)
            hosts = _entry_hosts(entry)
            if not hosts:
                verify_fill_origin(page_url, "")
            matched_host = None
            last_err: ControlError | None = None
            for eh in hosts:
                try:
                    verify_fill_origin(page_url, eh)
                    matched_host = eh
                    break
                except ControlError as err:
                    last_err = err
            if matched_host is None:
                raise last_err or ControlError("forbidden_path", "kayıt alan adı açık sayfayla eşleşmiyor")
            pw = entry.get("password") or ""
            if not pw:
                raise ControlError("not_found", "bu kayıtta şifre boş")
            user = entry.get("username") or ""
            site = site_of(entry)
            eh = entry.get("host") or ""
            del payload
            self._touch()
            LOG.info("kasa: kabuk form doldurma için kimlik bilgisi teslim edildi")
            return {"username": user, "password": pw, "site": site, "entry_host": eh}

    def _find(self, payload: dict[str, Any], entry_id: str) -> dict[str, Any]:
        for e in payload["entries"]:
            if e.get("id") == entry_id:
                return e
        raise ControlError("not_found", "kayıt yok")

    def copy(self, params: p.KasaCopyParams) -> p.KasaCopyResult:
        with self._lock:
            self._require_unlocked()
            self._need_grant("copy", f"{params.id}:{params.field}", params.grant)
            payload = self._read()
            entry = self._find(payload, params.id)
            site = site_of(entry)
            if params.field == "password" and site not in payload["approvals"]:
                raise ControlError("approval_required", f"{site} için ilk kullanım onayı gerekli")
            value = entry.get(params.field) or ""
            del payload
            if not value:
                raise ControlError("not_found", "bu kayıtta o alan boş")
            seconds = int(self._settings.get("clipboard_seconds", 20))
            try:
                clip = self._get_clipboard()
                self._clear_clipboard_now()
                seq = clip.set_text(value)
            except ClipboardError as e:
                raise ControlError("busy", f"panoya kopyalanamadı: {e}") from None
            finally:
                del value
            self._clip_seq = seq
            self._clip_retry = 0
            self._mark_clip_pending(seq)
            self._arm_clip_timer(seconds, seq)
            LOG.info("kasa: panoya kopyalandı (%s)", params.field)
            return p.KasaCopyResult(field=params.field, site=site, clear_after_s=seconds)

    def _get_clipboard(self) -> Clipboard:
        if self._clipboard is None:
            if self._clipboard_factory is None:
                from .winapi import WinClipboard

                self._clipboard_factory = WinClipboard
            self._clipboard = self._clipboard_factory()
        return self._clipboard

    def _arm_clip_timer(self, delay: float, seq: int) -> None:
        if self._clip_timer is not None:
            self._clip_timer.cancel()
        t = threading.Timer(delay, self._clear_clipboard_timer, args=(seq,))
        t.daemon = True
        self._clip_timer = t
        t.start()

    def _mark_clip_pending(self, seq: int) -> None:
        try:
            crypto.atomic_write(self.clip_pending_path, json.dumps({"seq": seq}).encode(), backup_current=False)
        except OSError:
            LOG.warning("kasa: bekleyen pano işareti yazılamadı")

    def _clear_clip_pending(self) -> None:
        with contextlib.suppress(OSError):
            self.clip_pending_path.unlink(missing_ok=True)

    def clear_stale_clipboard(self) -> None:
        """O3: önceki daemon çöktüyse/öldürüldüyse panoda bıraktığı şifre (sıra numarası değişmediyse) silinir."""
        try:
            seq = int(json.loads(self.clip_pending_path.read_text(encoding="utf-8"))["seq"])
        except FileNotFoundError:
            return
        except (OSError, ValueError, TypeError, KeyError):
            self._clear_clip_pending()
            return
        with self._lock:
            if self._clip_seq is None:
                self._clip_seq = seq
                self._clip_retry = 0
                self._clear_clipboard_now()

    def _clear_clipboard_timer(self, seq: int) -> None:
        with self._lock:
            if self._clip_seq == seq:
                self._clear_clipboard_now()

    def _clear_clipboard_now(self) -> None:
        if self._clip_timer is not None:
            self._clip_timer.cancel()
            self._clip_timer = None
        seq = self._clip_seq
        if seq is None:
            return
        try:
            self._get_clipboard().clear_if(seq)
        except ClipboardError:
            # O3: silinemedi (pano başka uygulamada açık): sıra numarası korunur, geri çekilerek yeniden denenir
            if self._clip_retry < len(CLIP_RETRY_S):
                delay = CLIP_RETRY_S[self._clip_retry]
                self._clip_retry += 1
                LOG.warning("kasa: pano temizlenemedi; %d sn sonra yeniden denenecek", delay)
                self._arm_clip_timer(delay, seq)
            else:
                LOG.warning("kasa: pano temizlenemedi; deneme sınırı doldu (işaret sonraki açılışta denenecek)")
                self._clip_seq = None
            return
        self._clip_seq = None
        self._clip_retry = 0
        self._clear_clip_pending()

    def approve(self, params: p.KasaSiteParams) -> p.Empty:
        self._require_unlocked()
        self._need_grant("approve", params.site, params.grant)

        def apply(payload: dict[str, Any]) -> None:
            if not any(site_of(e) == params.site for e in payload["entries"]):
                raise ControlError("not_found", "bu site için kayıt yok")
            payload["approvals"][params.site] = _ms()
        self._mutate(apply)
        return p.Empty()

    def revoke(self, params: p.KasaSiteParams) -> p.Empty:
        self._mutate(lambda payload: payload["approvals"].pop(params.site, None))
        return p.Empty()

    def delete(self, params: p.KasaEntryIdParams) -> p.Empty:
        self._require_unlocked()
        self._need_grant("delete", params.id, params.grant)

        def apply(payload: dict[str, Any]) -> None:
            entry = self._find(payload, params.id)
            payload["entries"].remove(entry)
            site = site_of(entry)
            if not any(site_of(e) == site for e in payload["entries"]):
                payload["approvals"].pop(site, None)
        self._mutate(apply)
        self._emit()
        return p.Empty()

    # ---------------------------------------------------------------- içe aktarım

    def _import_path(self, raw: str) -> Path:
        path = Path(raw.strip().strip('"'))
        if not path.is_absolute():
            raise ControlError("bad_request", "tam dosya yolu gerekli")
        real = Path(os.path.realpath(path))
        if real.parent == Path(os.path.realpath(self.dir)):
            raise ControlError("forbidden_path", "kasa klasöründeki dosya içe aktarılamaz")
        return real

    def import_file(self, params: p.KasaImportParams) -> p.KasaImportResult:
        self._require_unlocked()
        self._need_grant("import", params.path, params.grant)  # O4: belirteç kullanıcının onayladığı yola bağlı
        path = self._import_path(params.path)
        try:
            parsed = importer.parse_file(path, params.format, export_password=params.export_password)
        except importer.ImportError_ as e:
            raise ControlError("bad_request", str(e)) from None

        def apply(payload: dict[str, Any]) -> tuple[int, int]:
            seen: dict[tuple[str, str, str, str], list[dict[str, Any]]] = {}
            for e in payload["entries"]:
                seen.setdefault(importer.dedupe_key(e), []).append(e)
            room = importer.MAX_ITEMS - len(payload["entries"])
            added = dup = 0
            now = _ms()
            for e in parsed.entries:
                ayni = seen.setdefault(importer.dedupe_key(e), [])
                for var in ayni:  # yinelenenin notu/TOTP'si/ek adresi atılmaz: kullanıcı kaynağı sonra siliyor
                    ek = importer.ek_bilgi(var, e)
                    if ek is not None:
                        if ek:
                            var.update(ek, updated=now)
                        dup += 1
                        break
                else:
                    if added >= room:
                        raise ControlError("limit_reached", f"kasa en çok {importer.MAX_ITEMS} kayıt tutar")
                    kayit = {**e, "id": secrets.token_hex(8), "created": now, "updated": now,
                             "source": parsed.source_label}
                    ayni.append(kayit)
                    payload["entries"].append(kayit)
                    added += 1
            return added, dup

        added, dup = self._mutate(apply)
        self._last_import = str(path)
        parsed.entries.clear()
        LOG.info("kasa: içe aktarım (%s) %d yeni, %d yinelenen", parsed.detected_format, added, dup)
        self._emit()
        return p.KasaImportResult(
            added=added, duplicates=dup, skipped_non_login=parsed.skipped_non_login,
            skipped_invalid=parsed.skipped_invalid, total=parsed.total,
            can_delete_source=True, detected_format=parsed.detected_format,
            secure_delete_hint=importer.SECURE_DELETE_HINT,
        )

    def delete_source(self, params: p.KasaPathParams) -> p.Empty:
        """Yalnız bu oturumda içe aktarılan son dosya sıfırla ezilerek (en iyi çaba güvenli silme) silinir."""
        with self._lock:
            if self._last_import is None:
                raise ControlError("bad_request", "silinecek içe aktarım dosyası yok")
            real = os.path.realpath(Path(params.path.strip().strip('"')))
            if os.path.normcase(real) != os.path.normcase(self._last_import):
                raise ControlError("forbidden_path", "yalnız son içe aktarılan dosya silinebilir")
            target = Path(real)
            try:
                if target.is_file():
                    size = target.stat().st_size
                    if 0 < size <= importer.MAX_IMPORT_BYTES:
                        with open(target, "r+b") as f:
                            chunk = b"\x00" * 65536
                            left = size
                            while left > 0:
                                n = min(left, len(chunk))
                                f.write(chunk[:n])
                                left -= n
                            f.flush()
                            os.fsync(f.fileno())
                target.unlink()
            except FileNotFoundError:
                pass
            except OSError:
                raise ControlError("internal", "dosya silinemedi (açık olabilir)") from None
            self._last_import = None
        self._emit()
        return p.Empty()


def settings_target(idle: int | None, clip: int | None) -> str:
    """Ayar onayının bağlandığı hedef (kabuk aynı biçimi üretir): '15:20', boş alan '-'."""
    return f"{'-' if idle is None else idle}:{'-' if clip is None else clip}"


def _disk_hasari(e: OSError) -> bool:
    """Kalıcı okuma hatası (bozuk sektör, aygıt hatası): yalnız bunda sağlam yedeğe geçilir."""
    return e.errno == errno.EIO or getattr(e, "winerror", None) in (23, 1117)  # ERROR_CRC, ERROR_IO_DEVICE


def _okunamiyor() -> ControlError:
    return ControlError("busy", "kasa dosyası şu an okunamıyor (başka bir program açık tutuyor olabilir); "
                                "biraz sonra tekrar deneyin")


def _generation(payload: dict[str, Any]) -> int:
    g = payload.get("generation")
    return g if type(g) is int and g >= 0 else 0


def _payload(data: dict[str, Any]) -> dict[str, Any]:
    entries = data.get("entries")
    approvals = data.get("approvals")
    return {**data, "entries": [e for e in entries if isinstance(e, dict) and e.get("id")] if isinstance(entries, list) else [],
            "approvals": approvals if isinstance(approvals, dict) else {}}


def setup_kasa(app: Any) -> KasaService:
    """Kasa komutlarını ControlHub'a bağlar (`wiring.py`). Argon2/disk işi olay döngüsünü tutmasın: to_thread."""
    import asyncio

    st = app.state
    hub = st.hub
    loop_ref: dict[str, Any] = {}

    def publish(status: p.KasaStatus) -> None:
        loop = loop_ref.get("loop")
        if loop is None:
            return
        loop.call_soon_threadsafe(hub.publish, "kasa.changed", status)

    def publish_fill(prompt: p.KasaFillPrompt) -> None:
        loop = loop_ref.get("loop")
        if loop is None:
            return
        loop.call_soon_threadsafe(hub.publish, "kasa.fill.requested", prompt)

    def get_open_tab(page_id: str | None) -> dict[str, Any] | None:
        browser = getattr(st, "browser", None)
        return browser.get_open_tab(page_id) if browser is not None else None

    from .onay import ShellChannel
    from .oturum import SessionWatcher

    svc = KasaService(st.config.data_dir, publish=publish, publish_fill=publish_fill, get_open_tab=get_open_tab)
    st.kasa = svc
    channel = ShellChannel(svc.grants, st.config.root, st.config.port, fill_fn=svc.fill_secret_for_shell)
    watcher = SessionWatcher(lambda reason: svc.lock(reason=reason))  # D6: Win+L / uyku / oturum kapanışı
    st.kasa_channel = channel

    async def _grab() -> None:
        loop_ref["loop"] = asyncio.get_running_loop()
        await asyncio.to_thread(channel.start)
        await asyncio.to_thread(watcher.start)
        await asyncio.to_thread(svc.clear_stale_clipboard)  # O3: çöken önceki daemon'un panoda bıraktığı

    def _shutdown() -> None:
        svc.lock(reason="kapanış")
        channel.stop()
        watcher.stop()

    app.router.add_event_handler("startup", _grab)
    app.router.add_event_handler("shutdown", _shutdown)

    def threaded(fn: Callable[[Any], Any]) -> Callable[[Any], Any]:
        async def run(params: Any) -> Any:
            return await asyncio.to_thread(fn, params)
        return run

    for cmd, fn in {
        "kasa.status": svc.status, "kasa.setup": svc.setup, "kasa.unlock": svc.unlock,
        "kasa.unlock_remembered": svc.unlock_remembered, "kasa.forget_device": svc.forget_device,
        "kasa.lock": svc.lock, "kasa.settings": svc.settings, "kasa.change_password": svc.change_password,
        "kasa.list": svc.list, "kasa.lookup": svc.lookup, "kasa.copy": svc.copy, "kasa.approve": svc.approve,
        "kasa.revoke": svc.revoke, "kasa.delete": svc.delete, "kasa.import": svc.import_file,
        "kasa.import.delete_source": svc.delete_source,
        "kasa.fill.candidates": svc.fill_candidates, "kasa.fill.request": svc.fill_request,
    }.items():
        hub.register(cmd, threaded(fn))
    return svc

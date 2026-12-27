"""Migration koşucusu: sürüm tablosu, öncesinde dosya yedeği, hata olursa MigrationError.

Dosya adı `NNNN_ad.sql`. Uygulanmış dosyanın sağlama toplamı değişirse (dosya düzenlenmişse) hata verir.
"""

import contextlib
import hashlib
import logging
import re
import sqlite3
import time
from pathlib import Path

LOG = logging.getLogger("masa.db")
_NAME = re.compile(r"^(\d{4})_([a-z0-9_]+)\.sql$")
KEEP_BACKUPS = 5
_BACKUP = re.compile(r"^masa\.db\.v\d+\.\d+\.bak$")  # yalnız bu koşucunun ürettiği ad biçimi


# Yorum metni sonradan değişen dosyaların ESKİ sağlama toplamları (sürüm -> kabul edilen sha256). Eski kullanıcı
# veritabanları bu toplamı kaydetmiştir; içerik (SQL) aynı kaldığı için kabul edilir. Yeni toplam da geçerlidir.
LEGACY_SHA256: dict[int, frozenset[str]] = {
    2: frozenset({"19249857f377c79ab85a925b42a7dcf6b7e06a347bf7ed45c02f37636f474280"}),  # 0002_notes.sql: ilk yorum satırı
}


class MigrationError(Exception):
    pass


def _discover(directory: Path) -> list[tuple[int, str, str, str]]:
    """(sürüm, ad, sql, sha256) listesi, sürüme göre sıralı."""
    found = []
    for path in sorted(directory.glob("*.sql")):
        m = _NAME.match(path.name)
        if m is None:
            raise MigrationError(f"geçersiz migration dosya adı: {path.name}")
        sql = path.read_text(encoding="utf-8")
        found.append((int(m.group(1)), m.group(2), sql, hashlib.sha256(sql.encode("utf-8")).hexdigest()))
    versions = [v for v, *_ in found]
    # Sürümler 1'den başlayan, artan ve benzersiz olmalı (0.6.0: 0001..0020 ardışık).
    # Uygulanmış bir sürümün dosyası silinirse hata verilir.
    if versions != sorted(set(versions)) or (versions and versions[0] != 1):
        raise MigrationError(f"migration sürümleri 1 ile başlayan benzersiz artan dizi olmalı: {versions}")
    return found


def _backup(conn: sqlite3.Connection, backup_dir: Path, version: int) -> Path:
    backup_dir.mkdir(parents=True, exist_ok=True)
    dest = backup_dir / f"masa.db.v{version}.{int(time.time() * 1000)}.bak"
    out = sqlite3.connect(dest)
    try:
        conn.backup(out)  # WAL'ı da kapsar; çalışan bağlantıdan tutarlı kopya
    except BaseException:
        out.close()
        with contextlib.suppress(OSError):  # yarım dosya sonraki budamada sağlam yedeğin yerini almasın
            dest.unlink()
        raise
    out.close()
    ours = [p for p in backup_dir.iterdir() if p.is_file() and _BACKUP.match(p.name)]
    for old in sorted(ours, key=lambda p: p.stat().st_mtime)[:-KEEP_BACKUPS]:
        try:
            old.unlink(missing_ok=True)
        except OSError as e:  # eski yedek silinemezse migration yine de uygulanır
            LOG.warning("eski migration yedeği silinemedi (%s)", type(e).__name__)
    return dest


def migrate(conn: sqlite3.Connection, directory: Path, backup_dir: Path | None) -> int:
    """Bekleyen migration'ları uygular; son sürümü döner. `conn` autocommit (isolation_level=None) olmalı."""
    available = _discover(directory)
    try:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS schema_migrations ("
            "version INTEGER PRIMARY KEY, name TEXT NOT NULL, sha256 TEXT NOT NULL, applied_at INTEGER NOT NULL)")
        applied = {v: sha for v, sha in conn.execute("SELECT version, sha256 FROM schema_migrations")}
    except sqlite3.Error as e:
        raise MigrationError(f"sürüm tablosu okunamadı: {e}") from e
    available_versions = [v for v, *_ in available]
    newest = available_versions[-1] if available_versions else 0
    if applied:
        if max(applied) > newest:
            raise MigrationError(f"veritabanı sürümü ({max(applied)}) bu daemon'dan yeni ({newest})")
        missing = sorted(set(applied) - set(available_versions))
        if missing:
            raise MigrationError(f"veritabanındaki migration dosyaları eksik: {missing}")
    for version, _name, _sql, sha in available:
        if version in applied and applied[version] != sha and applied[version] not in LEGACY_SHA256.get(version, ()):
            raise MigrationError(f"uygulanmış migration değişmiş: {version:04d}")
    pending = [m for m in available if m[0] not in applied]
    if not pending:
        return newest
    if applied and backup_dir is not None:
        try:
            backup = _backup(conn, backup_dir, max(applied))
        except (OSError, sqlite3.Error) as e:
            raise MigrationError(f"migration öncesi yedek alınamadı: {type(e).__name__}") from e
        LOG.info("migration öncesi yedek: %s", backup.name)
    for version, name, sql, sha in pending:
        stamp = f"INSERT INTO schema_migrations VALUES ({version}, '{name}', '{sha}', {int(time.time() * 1000)});"
        try:
            conn.executescript(f"BEGIN;\n{sql}\n{stamp}\nCOMMIT;")
        except sqlite3.Error as e:
            try:
                conn.execute("ROLLBACK")
            except sqlite3.Error:
                pass  # işlem zaten kapanmış
            raise MigrationError(f"migration {version:04d} başarısız: {e}") from e
        LOG.info("migration uygulandı: %04d_%s", version, name)
    return newest

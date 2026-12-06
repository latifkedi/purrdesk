"""SQLite katmanı (plan §4.7): bağlantı, migration, ayarlar, etkinlik, terminal geçmişi."""

from .migrate import MigrationError, migrate
from .store import Database, SafeModeError

__all__ = ["Database", "MigrationError", "SafeModeError", "migrate"]

"""Bileşen portu tahsisi: aralıktaki ilk boş port. Daemon portu asla verilmez."""

from ..runtime import bind_exclusive


def free(host: str, port: int) -> bool:
    """Port bağlanabilir mi (SO_EXCLUSIVEADDRUSE: başka biri dinliyorsa ya da tutuyorsa False)."""
    sock = bind_exclusive(host, port)
    if sock is None:
        return False
    sock.close()
    return True


def pick(host: str, rng: tuple[int, int], taken: set[int], forbidden: int) -> int | None:
    """[alt, üst] içinde, başka bileşende olmayan, daemon portundan farklı ve bağlanabilir ilk port; yoksa None.
    Yarış (seçim ile bileşenin bağlanması arası) bileşen bağlanamazsa çökme/yeniden deneme yoluyla kapanır."""
    for port in range(rng[0], rng[1] + 1):
        if port != forbidden and port not in taken and free(host, port):
            return port
    return None

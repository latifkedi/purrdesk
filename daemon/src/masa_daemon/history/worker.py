"""P29: dizinleyici ayrı süreçte (düşük öncelik). Daemon'un olay döngüsüyle GIL paylaşmaz; GB'lık dökümler
terminal akışını yavaşlatmaz.

Girdi stdin'den JSON: {"db": yol, "roots": [[config_dir, hesap|null], ...], "folders": {proje: klasör}}.
Çıktı stdout'a tek satır JSON istatistik.
"""

import json
import sys
from pathlib import Path

import psutil

from .ingest import Indexer, Root
from .service import project_matcher


def parent_gone(pid: int | None, ctime: float | None) -> bool:
    """Daemon (ebeveyn) sert kapandıysa yetim kalma: pid yok ya da başka süreç yeniden kullanmış."""
    if pid is None:
        return False
    try:
        started = psutil.Process(pid).create_time()
        return ctime is not None and abs(started - ctime) > 1.0
    except psutil.Error:
        return True


def main() -> int:
    job = json.loads(sys.stdin.read())
    pid, ctime = job.get("parent_pid"), job.get("parent_ctime")
    folders = {k: Path(v) for k, v in job.get("folders", {}).items()}
    roots = [Root(Path(d), a) for d, a in job["roots"]]
    idx = Indexer(job["db"], project_matcher(lambda: folders), vault_name=job.get("vault_name", ""))
    try:
        st = idx.run(roots, should_stop=lambda: parent_gone(pid, ctime), pause=0.001)
    finally:
        idx.close()
    print(json.dumps({"files": st.files, "lines": st.lines, "bad": st.bad, "unknown": st.unknown,
                      "skipped_private": st.skipped_private}))
    return 0


if __name__ == "__main__":
    sys.exit(main())

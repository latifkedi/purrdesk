"""Masa Notlar kuyruğu için ajan CLI'si (P21).

Kullanım (depo .venv'i ile):
  python tools/notlar.py liste [--durum acik] [--json]
  python tools/notlar.py ekle "<metin>" [--proje <ad>]      metin "-" ise stdin'den okunur
  python tools/notlar.py durum <id> <acik|isleniyor|bitti|arsiv> [--not "<sonuç>"]

Daemon açıksa kontrol soketinden (token `data/runtime/daemon.json`), kapalıysa SQLite'tan doğrudan çalışır
(WAL + meşgul bekleme; eksik migration'lar yedekle uygulanır). İstek gönderildikten sonra bağlantı koparsa
SQLite'a düşülmez (aynı not iki kez eklenmesin). Notlardaki linkler bu araçla indirilmez/açılmaz.
"""

import argparse
import json
import sqlite3
import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "daemon" / "src"))

from masa_daemon import notes  # noqa: E402
from masa_daemon import protocol as p  # noqa: E402
from masa_daemon.config import load_config  # noqa: E402
from masa_daemon.db.migrate import MigrationError, migrate  # noqa: E402

LABELS = {"acik": "açık", "isleniyor": "işleniyor", "bitti": "bitti", "arsiv": "arşiv"}


class Unreachable(Exception):
    """Daemon'a istek gönderilemedi (kapalı, bayat daemon.json ya da eski sürüm): SQLite'a düşülür."""


class CliError(Exception):
    pass


def _daemon_call(data_dir: Path, cmd: str, data: dict, timeout: float = 5.0) -> dict:
    try:
        info = json.loads((data_dir / "runtime" / "daemon.json").read_text(encoding="utf-8"))
        port, token = int(info["port"]), str(info["token"])
    except (OSError, ValueError, KeyError, TypeError):
        raise Unreachable("daemon.json yok") from None
    from masa_daemon.runtime import instance_lock_held

    if not instance_lock_held(data_dir / "runtime"):
        raise Unreachable("daemon.json bayat (kilit boş)")  # portu başkası almış olabilir: token gönderilmez
    from websockets.exceptions import ConnectionClosed, InvalidHandshake
    from websockets.sync.client import connect

    sent = False
    try:
        with connect(f"ws://127.0.0.1:{port}/ws/control", open_timeout=2, close_timeout=1,
                     max_size=None, proxy=None) as ws:
            ws.send(json.dumps({"v": 1, "id": "h", "cmd": "hello",
                                "data": {"token": token, "protocol_version": p.PROTOCOL_VERSION}}))
            hello = json.loads(ws.recv(timeout=timeout))
            if not hello.get("ok"):
                raise Unreachable(f"hello reddedildi: {hello.get('error', {}).get('code')}")
            rid = uuid.uuid4().hex
            ws.send(json.dumps({"v": 1, "id": rid, "cmd": cmd, "data": data}))
            sent = True
            while True:
                msg = json.loads(ws.recv(timeout=timeout))
                if msg.get("id") == rid:
                    break
    except (OSError, TimeoutError, ConnectionClosed, InvalidHandshake, ValueError) as e:
        if sent:
            raise CliError(f"daemon yanıtı alınamadı ({type(e).__name__}); işlem yapılmış olabilir, `liste` ile bak") from None
        raise Unreachable(type(e).__name__) from None
    if msg.get("ok"):
        return msg.get("data", {})
    err = msg.get("error", {})
    if err.get("code") == "not_found" and "komut henüz yok" in err.get("message", ""):
        raise Unreachable("çalışan daemon eski sürüm")  # komut yoksa hiçbir şey yazılmadı
    raise CliError(err.get("message") or err.get("code") or "bilinmeyen hata")


def _open_db(data_dir: Path) -> sqlite3.Connection:
    data_dir.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(data_dir / "masa.db", timeout=10, isolation_level=None)
    conn.execute("PRAGMA busy_timeout=10000")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA journal_mode=WAL")  # daemon ile aynı kip
    for attempt in range(2):  # iki CLI aynı anda migration yaparsa ikincisi bir kez yeniden dener
        try:
            migrate(conn, ROOT / "migrations", data_dir / "backups")
            break
        except MigrationError as e:
            if attempt:
                conn.close()
                raise CliError(f"veritabanı açılamadı: {e}") from None
    return conn


def _direct(data_dir: Path, fn):
    conn = _open_db(data_dir)
    try:
        return fn(conn)
    except notes.NoteError as e:
        raise CliError(e.message) from None
    finally:
        conn.close()


def run(cmd: str, data: dict, data_dir: Path) -> tuple[object, str]:
    """(sonuç, yol) döner; yol 'daemon' ya da 'sqlite'."""
    try:
        return _daemon_call(data_dir, cmd, data), "daemon"
    except Unreachable:
        pass
    if cmd == "note.list":
        res = _direct(data_dir, lambda c: notes.list_notes(c, data.get("status")))
        return {"notes": [n.model_dump(mode="json") for n in res]}, "sqlite"
    if cmd == "note.add":
        res = _direct(data_dir, lambda c: notes.add_note(c, data["text"], source="cli", project=data.get("project")))
    else:
        res = _direct(data_dir, lambda c: notes.update_note(c, data["id"], status=data.get("status"),
                                                            agent_note=data.get("agent_note")))
    return res.model_dump(mode="json"), "sqlite"


def _fmt(n: dict) -> str:
    from datetime import datetime
    when = datetime.fromtimestamp(n["created_at"] / 1000).strftime("%d.%m %H:%M")
    head = f"#{n['id']} [{LABELS.get(n['status'], n['status'])}] {n['kind']} · {when}"
    if n.get("project"):
        head += f" · {n['project']}"
    body = "\n".join("    " + line for line in n["text"].split("\n")) if n.get("text") else "    (yalnız medya)"
    out = f"{head}\n{body}"
    media = n.get("media") or []
    if media:
        items = ", ".join(f"{m['original_name']} ({m['mime']})" for m in media)
        out += f"\n    ekler: {items}"
    if n.get("agent_note"):
        out += f"\n    ajan: {n['agent_note']}"
    return out


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description="Masa Notlar kuyruğu")
    ap.add_argument("--root", type=Path, default=ROOT, help="Masa depo kökü (masa.toml burada)")
    sub = ap.add_subparsers(dest="komut", required=True)
    ls = sub.add_parser("liste", help="notları listele (en yeni üstte)")
    ls.add_argument("--durum", choices=notes.STATUSES)
    ls.add_argument("--json", action="store_true")
    add = sub.add_parser("ekle", help="not ekle")
    add.add_argument("metin")
    add.add_argument("--proje")
    st = sub.add_parser("durum", help="not durumunu değiştir")
    st.add_argument("id", type=int)
    st.add_argument("durum", choices=notes.STATUSES)
    st.add_argument("--not", dest="sonuc", help="işleyen ajanın kısa sonucu")
    args = ap.parse_args(argv)

    try:
        data_dir = load_config(args.root).data_dir
        if args.komut == "liste":
            res, _ = run("note.list", {"status": args.durum}, data_dir)
            items = res["notes"]
            if args.json:
                print(json.dumps(items, ensure_ascii=False, indent=2))
            elif not items:
                print("not yok")
            else:
                print("\n\n".join(_fmt(n) for n in items))
        elif args.komut == "ekle":
            text = sys.stdin.read() if args.metin == "-" else args.metin
            data = {"text": text, "source": "cli", **({"project": args.proje} if args.proje else {})}
            res, via = run("note.add", data, data_dir)
            print(f"eklendi #{res['id']} ({res['kind']}, {via})")
        else:
            if args.id < 1:
                raise CliError("not kimliği pozitif olmalı")
            data = {"id": args.id, "status": args.durum, **({"agent_note": args.sonuc} if args.sonuc is not None else {})}
            res, via = run("note.update", data, data_dir)
            print(f"#{res['id']} -> {LABELS[res['status']]} ({via})")
    except (CliError, ValueError, OSError, sqlite3.Error) as e:
        print(f"hata: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

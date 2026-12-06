"""U7 test fikstürü: sahte bileşen. Modlar: normal, crash-immediate, hang, spawn-children, freeze-later.

Port MASA_COMPONENT_PORT ortam değişkeninden gelir. CTRL_BREAK (nazik durdurma) normal modda çıkış yapar.
"""

import argparse
import os
import signal
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


def serve(freeze_after: float | None = None) -> None:
    start = time.monotonic()

    class H(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            if freeze_after is not None and time.monotonic() - start > freeze_after:
                time.sleep(120)  # yanıt vermiyor
            body = b'{"ok":true}'
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_a: object) -> None:
            pass

    ThreadingHTTPServer(("127.0.0.1", int(os.environ["MASA_COMPONENT_PORT"])), H).serve_forever()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", default="normal")
    ap.add_argument("--pidfile", default="")
    args = ap.parse_args()
    if args.mode == "crash-immediate":
        sys.exit(3)
    if args.mode == "hang":
        signal.signal(signal.SIGBREAK, signal.SIG_IGN)  # nazik durdurmayı yok sayar; port da açmaz
        while True:
            time.sleep(1)
    signal.signal(signal.SIGBREAK, lambda *_: os._exit(0))
    if args.mode == "spawn-children":
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(300)"])
        if args.pidfile:
            with open(args.pidfile, "w", encoding="utf-8") as f:
                f.write(str(child.pid))
    if args.mode == "freeze-later":
        threading.Thread(target=serve, args=(1.0,), daemon=True).start()
        while True:
            time.sleep(1)
    serve()


if __name__ == "__main__":
    main()

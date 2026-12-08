"""Daemon girişi: python -m masa_daemon [--root DİZİN] [--port N]. Plan §4.2.

Port: --port verilirse yalnız o (doluysa hata). Yoksa masa.toml/masa.local.toml `[daemon] port` (varsa) ve ardından
kullanıcıya özgü deterministik adaylar denenir (runtime.port_candidates); gerçekte bağlanan port daemon.json'a yazılır,
kabuk/hook/MCP/arayüz portu oradan okur.

Çıkış kodları: 0 normal kapanış ya da bu veri klasörünün daemon'u zaten çalışıyor; 1 bayat daemon.json silinemedi;
2 boş port yok (--port ile: port başka bir şeyde); 3 kilit kullanmayan eski sürüm Masa daemon'u hâlâ çalışıyor.
"""

import argparse
import dataclasses
import logging
import signal
import sys
from pathlib import Path

import uvicorn

from . import auth, runtime
from .app import create_app
from .config import ensure_default_dirs, load_config

LOG = logging.getLogger("masa")


class Daemon(uvicorn.Server):
    """Soket bağlanıp dinlemeye başlayınca daemon.json yazılır; kapanışta silinir."""

    def __init__(self, config: uvicorn.Config, json_path: Path, port: int, token: str,
                 read_token: str | None = None) -> None:
        super().__init__(config)
        self.json_path, self.port, self.token, self.read_token = json_path, port, token, read_token

    async def startup(self, sockets=None) -> None:
        await super().startup(sockets=sockets)
        if self.started:
            runtime.write_daemon_json(self.json_path, self.port, self.token, self.read_token)


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description="Purrdesk daemon")
    ap.add_argument("--root", type=Path)
    ap.add_argument("--port", type=int)
    # Kabuk (masa.exe) başlattı: daemon kapanınca arayüz yeniden bağlanır ve kabuk yeniden başlatır (sihirbaz sonrası).
    ap.add_argument("--managed", action="store_true")
    args = ap.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")  # konsol kod sayfasından bağımsız
    cfg = load_config(args.root, args.port)
    ensure_default_dirs(cfg)

    # Tek örnek port değil veri klasörü kilidiyle: aynı PC'deki başka kullanıcının daemon'u "bizimki" sanılmaz.
    if not runtime.acquire_instance_lock(cfg.runtime_dir):
        print("Purrdesk daemon zaten çalışıyor (bu kurulumun veri klasörü).")
        return 0
    # Kilit bizde: kalan daemon.json ya ölü daemon'undur ya da kilit kullanmayan eski sürüm (0.4.1) daemon'u hâlâ
    # yaşıyordur (güncelleyici durduramadıysa). İkincisinde aynı veri klasöründe iki daemon olmasın diye açılmayız.
    old = runtime.unlocked_daemon_alive(cfg.daemon_json)
    if old is not None:
        print(f"HATA: eski bir Purrdesk daemon süreci (pid {old}) bu veri klasöründe hâlâ çalışıyor. "
              "Görev Yöneticisi'nden kapatıp Purrdesk'i yeniden açın.", file=sys.stderr)
        return 3
    # /health'e sorulmaz (eski portu alan süreç eski pid'i taklit edebilir); bayat kayıt hemen silinir.
    try:
        stale = runtime.discard_stale_daemon_json(cfg.daemon_json)
    except OSError as e:
        print(f"HATA: {e}. Purrdesk'i yeniden açın.", file=sys.stderr)
        return 1
    if cfg.port_fixed:
        candidates = [cfg.port]
    else:
        avoid = tuple(c.port_range for c in cfg.components if c.port_range is not None)
        candidates = runtime.port_candidates(cfg.data_dir, cfg.port_pref, avoid)
    sock = port = None
    for port in candidates:
        if (sock := runtime.bind_exclusive(cfg.host, port)) is not None:
            break
    if sock is None or port is None:
        if not cfg.port_fixed:
            print(f"HATA: {cfg.host} üzerinde boş port bulunamadı ({len(candidates)} aday denendi). "
                  "masa.local.toml [daemon] port ile başka bir port verin.", file=sys.stderr)
        elif runtime.is_masa(cfg.host, cfg.port):
            print(f"HATA: {cfg.host}:{cfg.port} başka bir Purrdesk daemon'u (başka kullanıcı ya da kurulum) "
                  "tarafından kullanılıyor.", file=sys.stderr)
        else:
            print(f"HATA: {cfg.host}:{cfg.port} başka bir program tarafından kullanılıyor.", file=sys.stderr)
        return 2
    if port != cfg.port:
        print(f"Bilgi: tercih edilen port dolu; {cfg.host}:{port} kullanılıyor.")
    cfg = dataclasses.replace(cfg, port=port)

    token = auth.new_token()
    read_token = auth.new_token()
    runtime.setup_logging(cfg.logs_dir, token, read_token)
    runtime.attach_job_object()
    app = create_app(cfg, token)
    config = uvicorn.Config(app, log_config=None, access_log=False, log_level="warning",
                            timeout_graceful_shutdown=2)
    app.state.hub.read_token = read_token
    app.state.hub.managed = args.managed
    server = Daemon(config, cfg.daemon_json, cfg.port, token, read_token)
    app.state.hub.request_exit = lambda: setattr(server, "should_exit", True)
    if hasattr(signal, "SIGBREAK"):
        signal.signal(signal.SIGBREAK, lambda *_: setattr(server, "should_exit", True))
    LOG.info("daemon başlıyor %s:%s pid kaydı yazılacak%s", cfg.host, cfg.port,
             " (bayat daemon.json silindi)" if stale else "")
    try:
        server.run(sockets=[sock])
    finally:
        runtime.remove_daemon_json(cfg.daemon_json)
        LOG.info("daemon kapandı")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

# Masa

Masa, yerel masaüstü ajan komuta masasıdır: terminallerde yapay zekâ ajanlarını çalıştırır, bilgi deposu (vault) ve git çalışma ağaçlarının durumunu tek pencerede gösterir.

## Mimari (özet)
- `shell/` Tauri 2 kabuğu (pencere, tepsi, tek örnek, daemon başlatma, güncelleyici). İş mantığı yok.
- `daemon/` Python 3.14 (FastAPI, uvicorn, pywinpty); 127.0.0.1 üzerinde kullanıcı başına otomatik port (gerçek port `data/runtime/daemon.json`), JSON kontrol soketi + terminal başına ikili soket.
- `ui/` React 19 + TypeScript + Vite; yalnız yerel WebSocket konuşur.
- `protocol/` daemon'daki Pydantic modellerinden üretilen JSON Schema ve fixture'lar (`tools/gen_protocol.py`).
- `migrations/` SQLite şemaları · `tools/` yardımcı betikler · `docs/` web sitesi, `docs/gelistirici/` geliştirici belgeleri.
- `data/` (git dışı): `masa.db`, `runtime/`, `logs/`.

## Ayar
- `masa.toml`: varsayılan yollar, port, profiller, terminal üst sınırı.
- Makineye özgü ayar: `masa.local.toml` (git dışı; örnek: `masa.local.toml.ornek`).

## Doğrulama
- `kontrol.cmd`: depo genelindeki doğrulama adımlarını çalıştırır.
- Global paket kurma yok; Python `.venv`, Node `ui/node_modules`.

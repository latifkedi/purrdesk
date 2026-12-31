# Architecture decision records

The records are written in Turkish. This page indexes them in English. A few names inside them are historical: the app was called Masa, and "plan" refers to the original project plan, which is not in this repository.

| No. | Title | Summary | Record |
| --- | --- | --- | --- |
| 0001 | Tauri 2 shell | The desktop shell is Tauri 2 with Rust kept to window, tray, daemon start-up and notifications, falling back to pywebview if the shell trial fails. | [0001-kabuk-tauri.md](0001-kabuk-tauri.md) |
| 0002 | Python 3.14 daemon | The daemon is written in Python 3.14 with FastAPI, uvicorn and pywinpty, with set thresholds for replacing the terminal layer. | [0002-daemon-python.md](0002-daemon-python.md) |
| 0003 | React 19, TypeScript and Vite interface | The interface uses React 19, TypeScript, Vite and Zustand, with no ready-made component library or router. | [0003-arayuz-react.md](0003-arayuz-react.md) |
| 0004 | Local WebSocket with a versioned envelope and token | The connection stays on 127.0.0.1 with versioned JSON messages and a session token that is sent in the first message, never in the URL. | [0004-baglanti.md](0004-baglanti.md) |
| 0005 | The vault is the single source of truth | In phase 1 the app reads the vault and does not write to it, apart from the one exception in ADR 0020. | [0005-vault-kaynak.md](0005-vault-kaynak.md) |
| 0006 | Independent daemon and system tray | The daemon is a detached process so that terminals survive closing the window. | [0006-daemon-bagimsiz.md](0006-daemon-bagimsiz.md) |
| 0007 | Agent state only from evidence | Agent state comes from hooks, process information or session files, never from guessing at terminal output, and is "unknown" without evidence. | [0007-ajan-durumu-kanit.md](0007-ajan-durumu-kanit.md) |
| 0008 | The limit meter never invents numbers | Usage limits are read from `limit.json`, always shown with the measurement time and marked as old after 30 minutes. | [0008-limit-gostergesi.md](0008-limit-gostergesi.md) |
| 0009 | Dark purple design with amber for attention | Purple means the app itself, amber means an agent needs you, green is status only and red is error, replacing the earlier black-and-white design. | [0009-tasarim-siyah-beyaz.md](0009-tasarim-siyah-beyaz.md) |
| 0010 | A single Daily brief card | News and market data appear in one card fed by a separate script, so the app itself does not go online for it. | [0010-gunluk-bakis.md](0010-gunluk-bakis.md) |
| 0011 | Portability through masa.toml | All paths are relative to the roots in `masa.toml`, with machine-specific settings in `masa.local.toml` and data under `data/`. | [0011-tasinabilirlik.md](0011-tasinabilirlik.md) |
| 0012 | Repository layout | The repository is split into `shell/`, `ui/`, `daemon/`, `protocol/`, `migrations/`, `tools/` and `docs/adr/`. | [0012-depo-duzeni.md](0012-depo-duzeni.md) |
| 0013 | Sparing notifications | Notifications are silent, sent only for permission, your turn and errors while the window is unfocused, rate limited and free of prompt or terminal text. | [0013-bildirim-cimri.md](0013-bildirim-cimri.md) |
| 0014 | Pydantic models as the protocol source | The JSON Schema and TypeScript types are generated from the daemon's Pydantic models and checked by `kontrol.cmd`. | [0014-protokol-tek-kaynak.md](0014-protokol-tek-kaynak.md) |
| 0015 | A control socket and one binary socket per terminal | Terminal output has its own sockets so that a flood in one terminal does not stall the others or the interface. | [0015-iki-soket.md](0015-iki-soket.md) |
| 0016 | Polling the vault and limit.json | These files are checked once a second by modification time and size instead of with a file watcher, up to about 1,000 files. | [0016-yoklama-izleme.md](0016-yoklama-izleme.md) |
| 0017 | Liveness comes from the process | Whether an agent is alive is read from its process, not from how long its output has been silent. | [0017-canlilik-surecten.md](0017-canlilik-surecten.md) |
| 0018 | Vertical slices | Work is ordered in vertical slices so that every milestone can be tried in real use. | [0018-dikey-dilim.md](0018-dikey-dilim.md) |
| 0019 | Git workflow with package branches and no push | Each work package has its own branch and worktree, a separate agent merges after review, and nothing is pushed. | [0019-git-duzeni.md](0019-git-duzeni.md) |
| 0020 | One write to the vault: a line in inbox.md | The only write to the vault is appending one line to `inbox.md` from the "take a note" command. | [0020-vault-inbox.md](0020-vault-inbox.md) |

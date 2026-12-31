# Purrdesk

Purrdesk is a local desktop command desk that runs AI agents (Claude Code, Antigravity, Codex) in persistent terminals and shows the state of your personal knowledge base (vault) and git worktrees in one window.

This is the developer guide. A Turkish version is in [GELISTIRME.md](GELISTIRME.md).

> Since 0.4.2 the app is called **Purrdesk** (formerly Masa). The internal identifiers (`masa.exe`, `masa_daemon`, `masa.toml`, `MASA_*` variables, `masa_hook`/`masa_mcp`) stay the same for now; an installed Masa is upgraded in the same folder by the Purrdesk installer.

## What is Purrdesk?

- **Shell (`shell/`):** A light Tauri 2 desktop shell. It handles the window life cycle, the system tray, the single-instance lock, desktop notifications, and finding or starting the back-end process (`masa_daemon`). It holds no business logic (see `docs/kabuk-komutlari.md`).
- **Back end (`daemon/`):** A separate local server on Python 3.14, FastAPI, `uvicorn` and `pywinpty` (`127.0.0.1`, an automatic port per user; the real port is in `data/runtime/daemon.json`). It keeps terminals and agent sessions alive after the window closes, and offers a JSON WebSocket for control messages and a binary WebSocket for each terminal.
- **Interface (`ui/`):** Written with React 19, TypeScript, Vite and `xterm.js`. It talks to the daemon only over local WebSockets.
- **Protocol (`protocol/`):** JSON Schema and TypeScript types generated from the Pydantic models in the daemon.
- **Data (`data/`):** The runtime folder, not tracked by git (`masa.db`, `runtime/daemon.json`, `runtime/window.json`, `runtime/daily-brief.json`, `logs/`).

## Requirements

- **Operating system:** Windows 10 / 11 (64-bit, with ConPTY and WebView2)
- **Python:** Python 3.14+ and a `.venv` virtual environment at the repository root (including `pywinpty`)
- **Node.js:** Node.js 22.22.2+, 24.15.0+ or 26+ (see `engines` in `ui/package.json`) and `npm`, for the `ui/` dependencies and build
- **Rust:** Rust (`stable`, MSVC toolchain) and Cargo, to build `shell/src-tauri`

> **Rule:** Never install packages globally (`pip install`, `npm install -g`). All Python packages go into `.venv` and all Node packages into `ui/node_modules`.

## Installation

1. **Create the Python virtual environment and install the packages:**

   ```powershell
   cd <DEPO_YOLU>
   python -m venv .venv
   .\.venv\Scripts\python.exe -m pip install -e ".\daemon[dev]" pywinpty
   ```

   `<DEPO_YOLU>` stands for the path of your clone.

2. **Install the interface dependencies and build the production bundle:**

   ```powershell
   cd <DEPO_YOLU>\ui
   npm ci
   npm run build
   ```

3. **Machine-specific settings (optional):**

   The defaults are in `masa.toml`. To change machine-specific paths (`vault_root`, `code_root`) or the port, copy `masa.local.toml.ornek` to `masa.local.toml` and edit it:

   ```powershell
   cd <DEPO_YOLU>
   Copy-Item masa.local.toml.ornek masa.local.toml
   ```

4. **Build the Tauri shell (`masa.exe`):**

   ```powershell
   cd <DEPO_YOLU>\shell\src-tauri
   cargo build --release
   ```

   The executable is written to `<DEPO_YOLU>\shell\src-tauri\target\release\masa.exe`.

## Running

### Desktop app (`masa.exe`)

Run `<DEPO_YOLU>\shell\src-tauri\target\release\masa.exe` directly.

- On launch the shell looks for a running daemon through `data/runtime/daemon.json` and `GET /health`. If there is none, it starts `.venv\Scripts\pythonw.exe -m masa_daemon` as a detached background process.
- The `X` button at the top right hides the app to the system tray.
- The tray menu offers **Show**, **Quit** (the interface closes; the daemon and terminals keep running) and **Quit and close terminals** (asks for confirmation, then stops the daemon and the open terminals).

### Running the daemon on its own

To start the daemon in a console for development or diagnostics:

```powershell
cd <DEPO_YOLU>
$env:PYTHONPATH = "<DEPO_YOLU>\daemon\src"
.\.venv\Scripts\python.exe -m masa_daemon --root <DEPO_YOLU>
```

## Hook setup (Claude Code)

Purrdesk tracks the state of Claude Code sessions (`running`, `tool`, `permission`, `your_turn` and so on) from evidence sent by the `tools/masa_hook.py` bridge instead of guessing from terminal output. Details are in `docs/hook-kurulum.md` (Turkish).

- **Install:** Takes a timestamped backup of the existing `~/.claude/settings.json` (`settings.json.masa.<tarih>.bak`, where `<tarih>` is the date) and adds only the Purrdesk hook entries, leaving your other hooks alone:

  ```powershell
  .\.venv\Scripts\python.exe <DEPO_YOLU>\tools\masa_hook.py --install
  ```

- **Uninstall:** Removes only the Purrdesk hook entries (again after a `.bak` backup):

  ```powershell
  .\.venv\Scripts\python.exe <DEPO_YOLU>\tools\masa_hook.py --uninstall
  ```

## Daily brief scheduled task

The **Daily brief** card on the home screen (`data/runtime/daily-brief.json`) is filled by a separate collector script (`tools/daily_brief.py`), so the Purrdesk daemon never goes out to the network for it.

> **Important:** The scheduled task is **not installed automatically**. It is installed by hand, only if you want it.

- **Run once by hand:**

  ```powershell
  .\.venv\Scripts\python.exe <DEPO_YOLU>\tools\daily_brief.py
  ```

- **Register with Windows Task Scheduler (every 30 minutes by default):**

  ```powershell
  powershell -ExecutionPolicy Bypass -File <DEPO_YOLU>\tools\install_daily_brief_task.ps1
  ```

- **Remove the scheduled task:**

  ```powershell
  powershell -ExecutionPolicy Bypass -File <DEPO_YOLU>\tools\install_daily_brief_task.ps1 -Uninstall
  ```

## Tests and checks (`kontrol.cmd`)

`kontrol.cmd` at the repository root (the name means "check") runs all the checks in order:

1. `daemon`: `pytest` unit and integration tests
2. `ui`: a strict `tsc` check of the generated protocol types (`protocol.gen.ts`)
3. `ui`: `tsc --noEmit`, `eslint` and `vitest run`
4. `shell`: `cargo clippy --release -- -D warnings` and `cargo test` (builds `ui/dist` first if needed)
5. `ui`: Playwright end-to-end tests (they use Microsoft Edge)
6. `tools/surum.py --check` to confirm the version numbers match
7. `protocol`: `tools/gen_protocol.py --check` to confirm the schema and types are up to date

To run it:

```powershell
cd <DEPO_YOLU>
.\kontrol.cmd
```

To run only the Rust unit tests of the shell:

```powershell
cd <DEPO_YOLU>\shell\src-tauri
cargo test
```

## Troubleshooting

- **Daemon port:** The port is not fixed. Each Windows user and installation automatically gets its own port in the 38400-39399 range, so two users on one PC do not collide. The real port is in `data/runtime/daemon.json`. `[daemon] port` in `masa.local.toml` is only a preference; if that port is taken, an automatic one is used.
- **No free port found (`Daemon için boş port bulunamadı`):**
  Other programs hold every candidate port. Set a free one with `[daemon] port` in `masa.local.toml` and restart Purrdesk.
- **A stuck old daemon:**
  Only one daemon runs per installation (`data/runtime/daemon.lock`). If an old `pythonw.exe` / `python.exe` (`masa_daemon`) process stops responding, end it from Task Manager or PowerShell (`Stop-Process`) and open Purrdesk again.
- **"Daemon is not running" screen:**
  The interface shows it when the connection to the daemon drops. If the shell cannot get the daemon ready within 30 seconds, the screen is titled "Purrdesk could not start" and shows the reason. In both cases:
  - Make sure `.venv\Scripts\pythonw.exe` exists and the `masa_daemon` package is installed in `.venv`.
  - Use **Try again** to reconnect, or **Open log** to read the error log.
- **Log folder (`data/logs`):**
  The shell and daemon logs are in `<DEPO_YOLU>\data\logs\` (`shell.log` and others). As a security rule, session tokens, prompt text and terminal contents are never written to the logs.

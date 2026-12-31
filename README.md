<div align="center">

<img src="docs/assets/img/icon-192.png" alt="Purrdesk logo: a black cat peeking from behind an edge" width="96" height="96">

# Purrdesk

**One desk for all your AI agents. Three are working; Purrdesk tells you which one needs you.**

Purrdesk is a local-first Windows app that runs Claude Code, Antigravity, Codex and OpenCode side by side in real terminals, keeps them alive when you close the window, and pulls you in only when an agent is waiting for you.

[**Download**](../../releases/latest) &nbsp;·&nbsp; [Roadmap](#roadmap) &nbsp;·&nbsp; [Privacy](#privacy-and-security) &nbsp;·&nbsp; [Contributing](CONTRIBUTING.md)

![Status](https://img.shields.io/badge/status-preview-ffd166?labelColor=120c18)
![Platform](https://img.shields.io/badge/platform-Windows%2010%20%C2%B7%2011-6cc7ff?logo=windows&logoColor=white&labelColor=120c18)
![Tauri](https://img.shields.io/badge/Tauri-2-24C8DB?logo=tauri&logoColor=white&labelColor=120c18)
![React](https://img.shields.io/badge/React-19-61DAFB?logo=react&logoColor=black&labelColor=120c18)
![Python](https://img.shields.io/badge/daemon-Python-3776AB?logo=python&logoColor=white&labelColor=120c18)
![Local first](https://img.shields.io/badge/data-local%20only-4fe3c9?labelColor=120c18)
![License](https://img.shields.io/badge/license-MIT-978ba6?labelColor=120c18)

<br>

<a href="../../releases/latest">
  <img src="docs/assets/img/social-preview.png" alt="Purrdesk: one desk for all your AI agents" width="900">
</a>

</div>

---

## Why

Running several coding agents at once is powerful and messy. Terminal tabs pile up, one agent sits waiting for a "yes" while you read another, and the next session starts from zero because nobody wrote down where the last one stopped.

Purrdesk puts every agent in one window, keeps them alive when the window closes, brings the one that needs you to the front, and gives all of them a shared memory in plain Markdown.

## Three things that matter

1. **One desk for every agent.** Claude Code, Antigravity, Codex, OpenCode or any shell, each in a real terminal tab. A local daemon owns the terminals, so closing the window never ends a session.
2. **It tells you who needs you.** A hook bridge reports what each agent is really doing. Agents waiting for a permission or for your reply are listed first on the home screen, one click away from their terminal.
3. **A shared memory in plain Markdown.** An Obsidian-compatible vault with handoff notes, decisions and skills, so the next agent, in any tool, continues where the last one stopped.

## Features

- **Agent desk.** Tabs, split panes with draggable dividers (sizes are remembered) and a <kbd>Ctrl</kbd> + <kbd>K</kbd> command palette with global search across projects, notes, sessions and history.
- **A quiet, ink-like look.** Black and white, no neon accents, flat surfaces. Light and dark themes, an ink-circle theme switch and small motion that all respects *Reduce motion*.
- **Terminals that survive.** Close the window, reopen it, and every session is exactly where you left it.
- **Status you can trust.** Running, using a tool, waiting for permission, your turn, error: reported by hooks, not guessed from terminal text. Shapes as well as colours.
- **Chat view (experimental).** Turn it on in Settings > Preferences: a Claude or Codex session in a terminal pane is shown as chat bubbles, like Claude Desktop, with tool steps folded and a prompt box that types into the terminal. The terminal keeps running underneath; the classic view is one click away.
- **Chat history.** Past Claude Code, Codex, OpenCode and Antigravity sessions in one searchable list, with automatic session summaries and handoff cards.
- **In-app browser.** Its own persistent profile. Turn on *Share with agent* and the agent can read the page, marked as untrusted web data. Sharing switches off when the page changes.
- **Local password vault.** Purrdesk fills logins itself; the agent only learns that a field was filled. Import from Bitwarden, 1Password or Chrome.
- **Second brain and chief desk.** The installer can set up a Markdown vault with per-project handoff notes, decision logs, session history, an orchestration guide for a "chief" agent that splits work between other agents, and helper scripts.
- **Skills.** Reusable instruction packs written once in the vault and linked into every project for every agent. The installer ships 46 skills (14 of its own, 3 optional CLI fleet skills and 29 openly licensed third-party skills with their licences); third-party skills from elsewhere wait in quarantine until reviewed.
- **MCP server and client.** `tools/masa_mcp.py` is a small stdio MCP server that lets an agent ask Purrdesk for projects, handoff notes, agent states, git status and history. It uses a read-only token and never returns private notes; run `python tools/masa_mcp.py --print-config` to see the setup command. Purrdesk can also register external MCP servers for your agents.
- **Routines.** Scheduled agent runs with safe defaults and a kill switch.
- **Usage limits and cost.** Per-provider meters, including local token counts, so you know how much room is left before you start a long task.
- **Portable package.** Vault, projects and app in one folder you can carry.

> **Interface language:** English or Turkish, picked in **Settings > Appearance > Language** (or *System* to follow Windows). Since 0.6.9 the interface is in English apart from the system tray menu and a few messages that agents read.

## Keyboard shortcuts

| Shortcut | Action |
| --- | --- |
| `Ctrl+K` | Open the command palette |
| `Ctrl+1` through `Ctrl+9` | Go to the corresponding project |
| `Ctrl+Tab` | Go to the next tab |
| `Ctrl+Shift+Tab` | Go to the previous tab |
| `Ctrl+Shift+T` | Open a new terminal |
| `Ctrl+Shift+D` or `Ctrl+\` | Add a pane |
| `Ctrl+Shift+Right Arrow` | Go to the next pane |
| `Ctrl+Shift+Left Arrow` | Go to the previous pane |
| `Ctrl+Shift+W` | Close the terminal |
| `Ctrl+B` | Show or hide the side column (the left panel outside a project page) |
| `Ctrl+Shift+A` | Go to the agent that needs attention |
| `Ctrl+Shift+M` | Toggle the experimental chat view |

Use **Settings > Shortcuts** to change or disable a shortcut. Project shortcuts use the fixed `Ctrl+1` through `Ctrl+9` range.

## How it works

```mermaid
flowchart TB
  B["Browser<br/><sub>WebView2 profile</sub>"] -.- W
  W["Purrdesk window<br/><sub>Tauri shell · React · xterm.js</sub>"] -- "local WebSocket + token" --> D
  D["Local daemon<br/><sub>Python · 127.0.0.1 only</sub>"]
  D --> T["Terminals<br/><sub>Claude Code · Antigravity · Codex · OpenCode · PowerShell</sub>"]
  D --> H["Hook bridge<br/><sub>real agent states</sub>"]
  D --> V["Vault<br/><sub>Markdown · Obsidian-compatible</sub>"]
  D --> S["History<br/><sub>SQLite · events only</sub>"]
```

1. **Open a project.** Projects come from project cards in your vault.
2. **Start agents.** Each tool runs in its own tab, inside a real ConPTY terminal.
3. **Get pulled in only when needed.** The "needs you" list and a quiet Windows notification. Nothing else.

The window is a thin Tauri shell. All process, file and database work happens in the daemon, which closes nothing when the window closes.

## Privacy and security

| Principle | What it means |
|---|---|
| Local only | The daemon listens on `127.0.0.1` with a fresh token every launch. No account, no cloud sync. |
| Sensitivity gate (E0 to E4) | Every note carries a level; agents and outside tools only receive what that level allows. |
| Private folders stay closed | Folders marked private cannot be read, listed or written by any agent. |
| Passwords never go back to agents | The vault fills forms itself; secrets never appear in a tool result or a log. |
| Web pages are data | Shared pages are wrapped as untrusted, so page text cannot instruct your agent. |
| No prompts in logs | Activity history stores events and tool names, not prompts or terminal output. |

Purrdesk runs the agent CLIs you already have, with your own subscriptions. Those agents talk to their own providers, just as they would in a normal terminal.

## Download

Preview builds for Windows 10/11 (64-bit) are on the [GitHub Releases page](../../releases/latest). Each release lists the installer's SHA-256 hash. Verify it in PowerShell before running the installer:

```powershell
(Get-FileHash .\Purrdesk-Setup-<version>.exe -Algorithm SHA256).Hash.ToLower()
```

> **Unsigned preview notice:** Preview installers are **not code-signed**, so Windows SmartScreen may show a "Windows protected your PC" warning (click *More info → Run anyway* only after verifying the hash). **Automatic updates are switched off** in preview builds; check the Releases page for new builds or [build from source](#building-from-source).

**Requirements:** Windows 10 or 11, 64-bit, with WebView2. At least one agent CLI (Claude Code, Antigravity, Codex or OpenCode) if you want agents; a plain shell works without one. Python is bundled with the installer.

## Building from source

Purrdesk builds on Windows 10/11. You need Python 3.14+, Node.js 22.22.2+ (or 24.15.0+, 26+) with `npm`, and stable Rust with the MSVC toolchain. Packages are never installed globally: Python packages go into a `.venv` at the repository root and Node packages into `ui/node_modules`.

The internal names still use the project's original name, Masa (`masa.exe`, `masa_daemon`, `masa.toml`, `MASA_*` variables, `masa_hook`, `masa_mcp`). An existing Masa installation is upgraded in place by the Purrdesk installer.

1. **Create the Python virtual environment and install the daemon:**

   ```powershell
   cd <REPO_PATH>
   python -m venv .venv
   .\.venv\Scripts\python.exe -m pip install -e ".\daemon[dev]" pywinpty
   ```

2. **Install the interface dependencies and build it:**

   ```powershell
   cd <REPO_PATH>\ui
   npm ci
   npm run build
   ```

3. **Optional: machine-specific settings.** Defaults live in `masa.toml`. To change machine-specific paths (`vault_root`, `code_root`) or the port, copy the example file `masa.local.toml.ornek` to `masa.local.toml` and edit it:

   ```powershell
   cd <REPO_PATH>
   Copy-Item masa.local.toml.ornek masa.local.toml
   ```

4. **Build the Tauri shell:**

   ```powershell
   cd <REPO_PATH>\shell\src-tauri
   cargo build --release
   ```

   The executable is written to `<REPO_PATH>\shell\src-tauri\target\release\masa.exe`.

### Running

Start `masa.exe`. On launch the shell looks for a running daemon through `data/runtime/daemon.json` and `GET /health`; if none answers, it starts `.venv\Scripts\pythonw.exe -m masa_daemon` as a detached background process. The window's close button hides the app to the system tray. The tray menu offers **Show**, **Quit** (the window closes, the daemon and terminals keep running) and **Quit and close terminals** (asks first, then stops the daemon and every open terminal).

To run the daemon alone in a console for development or diagnostics:

```powershell
cd <REPO_PATH>
$env:PYTHONPATH = "<REPO_PATH>\daemon\src"
.\.venv\Scripts\python.exe -m masa_daemon --root <REPO_PATH>
```

### Claude Code hooks

Purrdesk follows Claude Code session states (`running`, `tool`, `permission`, `your_turn` and more) through the `tools/masa_hook.py` bridge instead of guessing from terminal output. Installing takes a timestamped backup of `~/.claude/settings.json` and adds only Purrdesk's hook entries, leaving existing hooks untouched; uninstalling removes only Purrdesk's entries (again after a backup):

```powershell
.\.venv\Scripts\python.exe <REPO_PATH>\tools\masa_hook.py --install
.\.venv\Scripts\python.exe <REPO_PATH>\tools\masa_hook.py --uninstall
```

More detail (in Turkish): [`docs/hook-kurulum.md`](docs/hook-kurulum.md).

### Tests

`kontrol.cmd` at the repository root (the name means "check") runs every check in order:

1. `daemon`: `pytest` unit and integration tests
2. `ui`: strict `tsc` check of the generated protocol types (`protocol.gen.ts`)
3. `ui`: `tsc --noEmit`, `eslint` and `vitest run`
4. `shell`: `cargo clippy --release -- -D warnings` and `cargo test` (builds `ui/dist` first if needed)
5. `ui`: Playwright end-to-end tests (they use Microsoft Edge)
6. `tools/surum.py --check` to confirm the version numbers match
7. `protocol`: `tools/gen_protocol.py --check` to confirm the schema and types are up to date

```powershell
cd <REPO_PATH>
.\kontrol.cmd
```

To run only the shell unit tests, use `cargo test` in `shell\src-tauri`.

The full developer guide is [DEVELOPMENT.md](DEVELOPMENT.md) (also in Turkish: [GELISTIRME.md](GELISTIRME.md)).

## Troubleshooting

- **Daemon port.** The port is not fixed: each Windows user and installation gets its own port in the 38400-39399 range, so two users on one PC never collide. The real port is in `data/runtime/daemon.json`. `[daemon] port` in `masa.local.toml` is only a preference; if it is taken, Purrdesk falls back to an automatic port.
- **No free port found.** Every candidate port is used by other programs. Set a free port with `[daemon] port` in `masa.local.toml` and restart Purrdesk.
- **A stuck old daemon.** Only one daemon runs per installation (`data/runtime/daemon.lock`). If an old `pythonw.exe` or `python.exe` (`masa_daemon`) process stops responding, end it from Task Manager or with `Stop-Process`, then open Purrdesk again.
- **"Daemon is not running" screen.** Shown when the connection to the daemon drops. If the shell cannot get the daemon ready within 30 seconds, the screen is titled "Purrdesk could not start" and shows the reason. Make sure `.venv\Scripts\pythonw.exe` exists and the `masa_daemon` package is installed in `.venv`, then use the retry button or open the log from the same screen.
- **Logs.** Shell and daemon logs are in `<REPO_PATH>\data\logs\` (`shell.log` and others). Session tokens, prompt text and terminal output are never written to logs.

## FAQ

**Does Purrdesk send my data anywhere?** The daemon listens only on `127.0.0.1`, and there is no account or cloud sync. Your agents talk to their own providers, exactly as they do in a normal terminal.

**Which agents work?** Claude Code, Antigravity, Codex and OpenCode, plus any shell. You need your own subscription for each agent CLI.

**Does it run on macOS or Linux?** No. Purrdesk is Windows 10/11 only for now (it relies on ConPTY and WebView2).

**Do I need Obsidian?** No. The vault is plain Markdown with front matter; it is Obsidian-compatible, not Obsidian-dependent.

**Is it free?** The source code is MIT-licensed. The Purrdesk name and logo are trademarks, see [TRADEMARKS.md](TRADEMARKS.md).

**Why is the installer unsigned?** Code signing is on the roadmap and comes before the first stable release.

## Roadmap

- [x] Agent desk with persistent terminals and real agent states
- [x] "Needs you" list and usage meters
- [x] In-app browser with agent sharing, local password vault
- [x] Markdown second brain, handoffs, skills, chief desk
- [x] Global search, chat history, routines, MCP server and client
- [x] Public source code (MIT)
- [x] English interface option (0.6.5, most pages in 0.6.6)
- [x] Experimental chat view for agent sessions (0.6.6; Stop, search, prompt history and plan in 0.6.10)
- [x] Worktrees inside the app: create, open with an agent, see changes, merge, clean up (0.7.0, merging in 0.7.1)
- [x] Custom and global shortcuts (0.7.1)
- [ ] Signed installer and auto-update
- [ ] First stable release

## Tech stack

| Layer | Built with |
|---|---|
| Shell | Tauri 2 (Rust), WebView2 |
| Interface | React 19, TypeScript, Vite, xterm.js |
| Daemon | Python, FastAPI, ConPTY (pywinpty), SQLite |
| Protocol | JSON Schema and TypeScript types generated from the daemon's Pydantic models |
| Vault | Plain Markdown with front matter, Obsidian-compatible |

## Contributing

Ideas, bug reports and questions are welcome. Read [CONTRIBUTING.md](CONTRIBUTING.md) first, and please open an issue before a large pull request. Be kind: see the [Code of Conduct](CODE_OF_CONDUCT.md). Security reports go through [SECURITY.md](SECURITY.md), not public issues.

Sources and inspirations for the vault and chief-desk design: [`docs/kaynaklar.md`](docs/kaynaklar.md) and [`docs/ilham-kaynaklari.md`](docs/ilham-kaynaklari.md) (both in Turkish).

## Licence

**MIT.** The source code is licensed under the [MIT License](LICENSE). The Purrdesk name and logo are trademarks and are not covered by this license; see [TRADEMARKS.md](TRADEMARKS.md). Bundled third-party skills keep their own licences, listed in [`docs/ucuncu-taraf-skilller.md`](docs/ucuncu-taraf-skilller.md).

Purrdesk is an independent project and is not affiliated with Anthropic, Google or OpenAI. Claude Code, Antigravity and Codex are trademarks of their respective owners.

---

<div align="center">

If Purrdesk sounds like the desk you want, **[star the repository](../../stargazers)** and watch for the first stable release.

</div>

<div align="center">

<img src="docs/assets/img/icon-192.png" alt="Purrdesk logo: a black cat peeking from behind an edge" width="96" height="96">

# Purrdesk

**One desk for all your AI agents. Three are working; Purrdesk tells you which one needs you.**

Purrdesk is a local-first Windows app that runs Claude Code, Antigravity and Codex side by side in real terminals, keeps them alive when you close the window, and pulls you in only when an agent is waiting for you.

[**Website**](https://latifkedi.github.io/purrdesk/) &nbsp;·&nbsp; [**Download v0.4.2-preview**](https://github.com/latifkedi/purrdesk/releases/tag/v0.4.2-preview) &nbsp;·&nbsp; [Türkçe](README.tr.md) &nbsp;·&nbsp; [Roadmap](#roadmap) &nbsp;·&nbsp; [Privacy](#privacy-and-security) &nbsp;·&nbsp; [Contributing](CONTRIBUTING.md)

![Release](https://img.shields.io/badge/preview-v0.4.2--preview-ffd166?labelColor=120c18)
![Platform](https://img.shields.io/badge/platform-Windows%2010%20%C2%B7%2011-6cc7ff?logo=windows&logoColor=white&labelColor=120c18)
![Tauri](https://img.shields.io/badge/Tauri-2-24C8DB?logo=tauri&logoColor=white&labelColor=120c18)
![React](https://img.shields.io/badge/React-19-61DAFB?logo=react&logoColor=black&labelColor=120c18)
![Python](https://img.shields.io/badge/daemon-Python-3776AB?logo=python&logoColor=white&labelColor=120c18)
![Agents](https://img.shields.io/badge/agents-Claude%20Code%20%C2%B7%20Antigravity%20%C2%B7%20Codex-a88bff?labelColor=120c18)
![Local first](https://img.shields.io/badge/data-local%20only-4fe3c9?labelColor=120c18)
![License](https://img.shields.io/badge/license-MIT-978ba6?labelColor=120c18)
[![Stars](https://img.shields.io/github/stars/latifkedi/purrdesk?style=flat&color=a88bff&labelColor=120c18)](https://github.com/latifkedi/purrdesk/stargazers)

<br>

<a href="https://github.com/latifkedi/purrdesk/releases/tag/v0.4.2-preview">
  <img src="docs/assets/demo.gif" alt="Purrdesk live demo: home screen, agent workspace, focus approval card, second brain vault and features" width="900">
</a>

<sub><b>v0.4.2-preview</b> is available for Windows 10/11 (<a href="https://github.com/latifkedi/purrdesk/releases/download/v0.4.2-preview/Purrdesk-Setup-0.4.2.exe">download installer</a> · unsigned preview · MIT source).</sub>

</div>

---

## Why

Running several coding agents at once is powerful and messy. Terminal tabs pile up, one agent sits waiting for a "yes" while you read another, and the next session starts from zero because nobody wrote down where the last one stopped.

Purrdesk is a local desktop app for Windows that puts every agent in one window, keeps them alive when the window closes, brings the one that needs you to the front, and gives all of them a shared memory in plain Markdown.

## Three things that matter

1. **One desk for every agent.** Claude Code, Antigravity, Codex or any shell, each in a real terminal tab. A local daemon owns the terminals, so closing the window never kills a session.
2. **It tells you who needs you.** A hook bridge reports what each agent is really doing. Permission prompts rise to a focus card with the exact command and one-click Allow / Deny.
3. **A shared memory in plain Markdown.** An Obsidian-compatible vault with handoff notes, decisions and skills, so the next agent, in any tool, continues where the last one stopped.

## Features

- **Agent desk.** Claude Code, Antigravity, Codex or any shell, each in a real terminal tab. Tabs, split panes and a <kbd>Ctrl</kbd> + <kbd>K</kbd> command palette.
- **Terminals that survive.** A local daemon owns the terminals. Close the window, reopen it, and every session is exactly where you left it.
- **Status you can trust.** A hook bridge reports what each agent is actually doing: running, using a tool, waiting for permission, your turn, error. Shapes as well as colours.
- **Focus card.** Permission prompts rise to the top layer of the home screen with the exact command and one-click Allow / Deny.
- **In-app browser.** Its own persistent profile. Flip *Share with agent* and the agent can read the page, marked as untrusted web data. Sharing switches off when the page changes.
- **Local password vault.** Purrdesk fills logins itself; the agent only learns that a field was filled. Import from Bitwarden, 1Password or Chrome.
- **Second brain.** An Obsidian-compatible Markdown vault: per-project handoff notes, decision logs, session history, ideas and an inbox.
- **MCP server.** `tools/masa_mcp.py` is a small stdio MCP server that lets an agent ask Purrdesk for projects, handoff notes, agent states, git status and history search. It connects to the local daemon with a read-only token and never returns private notes. Optional tools (with permission) let an agent drive the in-app browser; run `python tools/masa_mcp.py --print-config` to see the setup command.
- **Handoffs.** When one agent stops, the next one, in any tool, continues from the handoff note.
- **Skills.** Reusable instruction packs written once in the vault and linked into every project for every agent. Third-party skills wait in quarantine until reviewed.
- **Panels.** Today, Study, Ideas, Finance, News, Markets and Weather around the agents. Each can be turned off.
- **Usage limits.** Per-provider meters so you know how much room is left before you start a long task.
- **Portable package.** Vault, projects and app in one folder you can carry.

## How it works

```mermaid
flowchart TB
  B["Browser<br/><sub>WebView2 profile</sub>"] -.- W
  W["Purrdesk window<br/><sub>Tauri shell · React · xterm.js</sub>"] -- "local WebSocket + token" --> D
  D["Local daemon<br/><sub>Python · 127.0.0.1 only</sub>"]
  D --> T["Terminals<br/><sub>Claude Code · Antigravity · Codex · PowerShell</sub>"]
  D --> H["Hook bridge<br/><sub>real agent states</sub>"]
  D --> V["Vault<br/><sub>Markdown · Obsidian-compatible</sub>"]
  D --> S["History<br/><sub>SQLite · events only</sub>"]
```

1. **Open a project.** Projects come from project cards in your vault.
2. **Start agents.** Each tool runs in its own tab, inside a real ConPTY terminal.
3. **Get pulled in only when needed.** The focus card and a quiet Windows notification. Nothing else.

The window is a thin Tauri shell. All process, file and database work happens in the daemon, which closes nothing when the window closes.

## Privacy and security

| Principle | What it means |
|---|---|
| Local only | The daemon listens on `127.0.0.1` with a fresh token every launch. No account, no cloud sync. |
| Sensitivity gate (E0 to E4) | Every note carries a level; agents and outside tools only receive what that level allows. |
| Private folders stay closed | Folders marked personal cannot be read, listed or written by any agent. |
| Passwords never go back to agents | The vault fills forms itself; secrets never appear in a tool result or a log. |
| Web pages are data | Shared pages are wrapped as untrusted, so page text cannot instruct your agent. |
| No prompts in logs | Activity history stores events and tool names, not prompts or terminal output. |

Purrdesk runs the agent CLIs you already have, with your own subscriptions. Those agents talk to their own providers, just as they would in a normal terminal.

## Screenshots

| Home & Focus | Agent Workspace | Features & Vault |
|---|---|---|
| <img src="docs/assets/purrdesk-home.png" alt="Purrdesk home screen" width="290"> | <img src="docs/assets/purrdesk-workspace.png" alt="Purrdesk agent workspace" width="290"> | <img src="docs/assets/purrdesk-features.png" alt="Purrdesk features and panels" width="290"> |

## Download (v0.4.2-preview)

Purrdesk **v0.4.2-preview** is available as an early preview Windows installer on the [GitHub Releases page](https://github.com/latifkedi/purrdesk/releases/tag/v0.4.2-preview):

- **Installer:** [`Purrdesk-Setup-0.4.2.exe`](https://github.com/latifkedi/purrdesk/releases/download/v0.4.2-preview/Purrdesk-Setup-0.4.2.exe) (Windows 10/11 64-bit, 28.32 MB)
- **SHA-256:**
  ```text
  5cf4f9958c6e7b33afe525a33f9370c57de3cd50916646a7cfb621fcd91a7e9a
  ```
- **Verify in PowerShell:**
  ```powershell
  (Get-FileHash .\Purrdesk-Setup-0.4.2.exe -Algorithm SHA256).Hash.ToLower()
  ```

> **Unsigned preview notice:** This preview installer is **not code-signed**, so Windows SmartScreen may show a "Windows protected your PC" warning (click *More info → Run anyway* only after verifying the SHA-256 hash above). **Automatic updates are switched off** in preview builds; check the Releases page for new builds or [build from source](#building-from-source).

**Requirements:** Windows 10 or 11, 64-bit, with WebView2. At least one agent CLI (Claude Code, Antigravity or Codex) if you want agents; a plain shell works without one. Python is bundled with the installer.

## What is new in 0.4.2-preview

- **Purrdesk branding & in-place upgrade:** Visible app name, installer (`Purrdesk-Setup-0.4.2.exe`), window title and tray updated to **Purrdesk**. Existing Masa installations are adopted in place without moving folders or breaking paths.
- **Per-user deterministic port:** Each Windows user gets a conflict-free local daemon port automatically (runtime discovery via `data/runtime/daemon.json`).
- **Usage limits fix:** Stale cached usage windows are no longer shown as current; fresh local limit readings take precedence.
- **Field fixes & reliability:** Improved WebView2 error diagnostics and retry flow, cleaner first-run setup/onboarding recovery, and safer stale daemon detection.

## Building from source

The source code of version **0.4.2** is in this repository. Purrdesk builds on Windows 10/11 with Python 3.14, Node.js 20 and stable Rust (MSVC). In short:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".\daemon[dev]" pywinpty
cd ui; npm ci; cd ..
.\kontrol.cmd
```

Full developer guide (in Turkish): [GELISTIRME.md](GELISTIRME.md). Design notes and decision records are in [`docs/gelistirici/`](docs/gelistirici/).

## FAQ

**Does Purrdesk send my data anywhere?** The daemon listens only on `127.0.0.1`, and there is no account or cloud sync. Your agents talk to their own providers, exactly as they do in a normal terminal.

**Which agents work?** Claude Code, Antigravity and Codex, plus any shell. You need your own subscription for each agent CLI.

**Does it run on macOS or Linux?** No. Purrdesk is Windows 10/11 only for now (it relies on ConPTY and WebView2).

**Do I need Obsidian?** No. The vault is plain Markdown with front matter; it is Obsidian-compatible, not Obsidian-dependent.

**Is it free?** The source code is MIT-licensed. The Purrdesk name and logo are trademarks, see [TRADEMARKS.md](TRADEMARKS.md).

**Why is the installer unsigned?** Code signing is on the roadmap and comes before the first public release.

## Roadmap

- [x] Agent desk with persistent terminals and real agent states
- [x] Focus card, usage meters, panels
- [x] In-app browser with agent sharing, local password vault
- [x] Markdown second brain, handoffs, skills
- [x] Public source code (MIT)
- [ ] Signed installer and auto-update
- [ ] First public release
- [ ] Notifications and tasks from a phone

## Tech stack

| Layer | Built with |
|---|---|
| Shell | Tauri 2 (Rust), WebView2 |
| Interface | React 19, TypeScript, Vite, xterm.js |
| Daemon | Python, FastAPI, ConPTY (pywinpty), SQLite |
| Vault | Plain Markdown with front matter, Obsidian-compatible |
| Website | Static HTML, CSS and a little JavaScript in [`docs/`](docs/), no build step |

## Contributing

Ideas, bug reports and questions are welcome. Read [CONTRIBUTING.md](CONTRIBUTING.md) first; please open an issue before a large pull request. Look for issues labelled `good first issue`. Be kind: see the [Code of Conduct](CODE_OF_CONDUCT.md). Security reports go through [SECURITY.md](SECURITY.md), not public issues.

## Licence

**MIT.** The source code is licensed under the [MIT License](LICENSE). The Purrdesk name and logo are trademarks and are not covered by this license; see [TRADEMARKS.md](TRADEMARKS.md). The website font, Bricolage Grotesque, is used under the SIL Open Font License ([`docs/assets/fonts/`](docs/assets/fonts/)).

Purrdesk is an independent project and is not affiliated with Anthropic, Google or OpenAI. Claude Code, Antigravity and Codex are trademarks of their respective owners.

---

<div align="center">

If Purrdesk sounds like the desk you want, **[star the repository](https://github.com/latifkedi/purrdesk)** and watch for the first release.

<sub>Türkçe özet: [README.tr.md](README.tr.md)</sub>

</div>

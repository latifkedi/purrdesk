# Contributing to Purrdesk

Thanks for wanting to help. Purrdesk is a local-first Windows desk for AI coding agents (Claude Code, Antigravity, Codex). The project is young, so small, focused contributions are the easiest to review.

## Before you start

- Search [existing issues](https://github.com/latifkedi/purrdesk/issues) first.
- For anything larger than a small fix, open an issue (or a Discussion) before you write code, so we can agree on the direction.
- Look for issues labelled `good first issue`.
- Be kind. This project follows the [Code of Conduct](CODE_OF_CONDUCT.md).
- Security problems go through [SECURITY.md](SECURITY.md), never a public issue.

## Development setup

Purrdesk builds on Windows 10/11 with Python 3.14, Node.js 22.22.2+ (or 24.15.0+, 26+) and stable Rust (MSVC).

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".\daemon[dev]" pywinpty
cd ui; npm ci; cd ..
.\kontrol.cmd
```

`kontrol.cmd` runs the whole check: daemon tests (pytest), UI checks (tsc, eslint, vitest), shell checks (`cargo clippy`, `cargo test`), Playwright end-to-end tests, and the version and protocol consistency checks. It should be green before you open a pull request. The developer guide is [DEVELOPMENT.md](DEVELOPMENT.md) (Turkish: [GELISTIRME.md](GELISTIRME.md)); architecture decision records are in [`docs/adr/`](docs/adr/).

Repository layout in short: `shell/` (Tauri 2 shell, no business logic), `daemon/` (Python, FastAPI, runs on `127.0.0.1`), `ui/` (React 19 + TypeScript + Vite), `protocol/` (JSON Schema generated from the daemon models), `docs/` (website).

## Ground rules

These come from [AGENTS.md](AGENTS.md) and are enforced in review:

- Do not install packages globally. Python packages go in `.venv`, Node packages in `ui/node_modules`.
- Do not log prompts, tokens or terminal content.
- No remote scripts, fonts or images in the UI; the CSP is deliberately narrow.
- Do not skip or empty tests (`skip`, `only`, empty bodies). Do not disable TLS verification.
- Never commit secrets, personal paths or personal notes.
- If you change the protocol, regenerate it with `tools/gen_protocol.py` and check it with `--check`.
- Match the surrounding code style. Source comments and some internal docs are in Turkish; English is welcome in new code and docs.

## Pull requests

1. Fork, then branch from `main` (`fix/short-name` or `feat/short-name`).
2. Keep the change focused: one concern per pull request.
3. Add or update tests for behaviour changes.
4. Run `.\kontrol.cmd` and say so in the pull request.
5. Fill in the pull request template.

By contributing you agree that your contribution is licensed under the [MIT License](LICENSE). The Purrdesk name and logo are covered by [TRADEMARKS.md](TRADEMARKS.md), not by the MIT License.

## Kısa özet (TR)

- Küçük ve odaklı katkılar en kolay incelenir. Büyük değişiklikten önce issue ya da Discussion aç.
- Kurulum: yukarıdaki PowerShell adımları; geliştirici rehberi [GELISTIRME.md](GELISTIRME.md). Pull request'ten önce `.\kontrol.cmd` yeşil olmalı.
- Kurallar: global paket kurma, prompt/token/terminal içeriğini loglama, uzak betik/font ekleme, test atlama, sır commit etme yok.
- Protokolü değiştirirsen `tools/gen_protocol.py` ile yeniden üret.
- Katkın MIT lisansı altında olur; ad ve logo [TRADEMARKS.md](TRADEMARKS.md) kapsamındadır.
- Güvenlik açığı bildirimi: [SECURITY.md](SECURITY.md).

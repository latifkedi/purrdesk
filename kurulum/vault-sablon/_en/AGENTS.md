---
type: sistem
tags: [sistem, kurallar]
status: canonical
sensitivity: E0
guncelleme: "{{TARIH}}"
---
# AGENTS.md — Vault Schema (Purrdesk)

> This folder (`{{VAULT}}`) is your local Markdown / Obsidian memory. All AI agents follow these rules to read, update, and protect privacy boundaries.

## 1. Three-Layer Architecture
1. **Raw sources (`{{RAW_DATA_DIR}}`):** Immutable raw exports outside the vault (`.zip`, `.json`, `.csv`, `.html`, `.txt`). Never copy raw exports into the vault.
2. **Wiki (`{{VAULT}}`):** Evergreen synthesis notes, area hubs, project cards, and live handoff records.
3. **Schema (this file + `sistem/`):** Folder map, tag dictionary, note standard, and agent protocol.

## 2. Core Folder Map
- `Index.md`: Master router (≤5 KB) — core notes, areas, and active projects.
- `MAP.md`: One-screen human dashboard.
- `inbox.md`: Quick capture and single-line session dropbox (`- YYYY-MM-DD · Source · note`).
- `log.md`: Chronological maintenance, import, and schema change log.
- `00-ozet/`: Short user profile (`About me.md`), current focus (`Now.md`), and usage guide (`How to use this vault.md`).
- `01-alanlar/`: Topic and life-area hubs (MOC).
- `02-notlar/`: Flat evergreen knowledge, ideas, and synthesis pool.
- `03-kaynaklar/`: External source summaries (books, articles, videos, approved local imports).
- `planlar/`: Cross-project architecture plans, proposals, and analysis reports.
- `projeler/<Project>/`: Standard 5-file project workspace (`.md`, `- devir.md`, `- bağlam.md`, `- kararlar.md`, `- oturumlar.md`).
- `09-arsiv/`: Archived projects, old logs, and retired notes.
- `ozel/`: **E4 private folder.** Blocked from agents and UI (fail-closed); excluded via `.gitignore` if git is used.
- `sistem/`: `AJAN-TALIMATI.md`, `Tag dictionary.md`, `Note standard.md`, and `sablonlar/`.
- `skills/`: Local agent skill repository.

## 3. Workflow (Ingest · Query · Lint)
- **Ingest:** Keep raw archives in `{{RAW_DATA_DIR}}`; write only approved clean summaries into `03-kaynaklar/` (E3) or `ozel/` (E4); append one entry to `log.md`.
- **Query:** Start from `Index.md` and the relevant area/project note; save durable insights in `02-notlar/`.
- **Lint:** Periodically check broken links, orphan notes, tag consistency, and `00-ozet/Now.md` freshness (10 days).

## 4. Privacy & Security (E0–E4)
- `E0`–`E3`: Visible in the local UI; external AI sharing depends on `allow_external_ai` (default `false`).
- `E4`, `ozel/`, `.depolar/`, and notes with missing/malformed frontmatter are **fail-closed** hidden.
- Never write passwords, tokens, API keys, or private keys into vault notes.

Links: [[Index]] · [[MAP]] · [[AJAN-TALIMATI]] · [[Note standard]] · [[Tag dictionary]]

---
type: rehber
tags: [sistem, ajan]
status: canonical
sensitivity: E0
guncelleme: "{{TARIH}}"
---
# How to Use This Vault

> This vault (`{{VAULT}}`) works with any Markdown editor (Obsidian, VS Code, etc.) and local AI agents out of the box.

## 1. Daily Flow
- **Start of day:** Review [[Now]] and [[MAP]].
- **Quick capture:** Append one line to [[inbox]] (`- YYYY-MM-DD · Source · short note`).
- **Project work:** Keep the 5-file workspace under `projeler/<Project>/` (`devir`, `bağlam`, `kararlar`, `oturumlar`, main card) up to date.
- **Raw data imports:** Keep raw exports (`zip`, `json`, `csv`, `html`) outside the vault in `{{RAW_DATA_DIR}}`; store only approved clean summaries in `03-kaynaklar/` or `ozel/`.

## 2. Session Start Prompt (Copy-Paste)
Use this short prompt when starting a session in any terminal or web chat:

```text
My vault folder: {{VAULT}}
First read sistem/AJAN-TALIMATI.md, 00-ozet/Now.md, and the active project's
projeler/<Project>/<Project> - devir.md and bağlam.md notes.
Never read or modify ozel/ or .depolar/.
```

## 3. Session Close Prompt

```text
We are wrapping up: update devir, oturumlar, kararlar (if any), and bağlam
under projeler/<Project>/; clear the active worker line and append a single-line
summary to inbox.md.
```

## 4. Privacy Reminder
- `00-ozet/About me.md` defaults to **E3** (`allow_external_ai: false`).
- `ozel/` is **E4**; agents, MCP tools, and the Purrdesk UI never read it.

Links: [[AGENTS]] · [[AJAN-TALIMATI]] · [[Note standard]] · [[Index]]

---
type: sistem
tags: [sistem, gizlilik]
status: canonical
sensitivity: {{DUYARLILIK_OZEL}}
allow_external_ai: false
guncelleme: "{{TARIH}}"
---
# Private Folder (E4 — Blocked from Agents & UI)

> **Warning:** This folder (`ozel/`) is classified as **E4** by default.

- The Purrdesk daemon, UI, and MCP tools exclude `ozel/` **fail-closed**; files here are never read, indexed, or sent to external AI services.
- Health, finance, family notes, private journals, and sensitive Onboarding Wizard answers (Category 8) belong strictly in this folder.
- If you back up your vault with git, keep the `.gitignore` file here so sensitive files are never pushed to remote repositories.
- Do not store passwords, recovery codes, or API keys in plain text here; use Purrdesk's encrypted vault or a dedicated password manager instead.

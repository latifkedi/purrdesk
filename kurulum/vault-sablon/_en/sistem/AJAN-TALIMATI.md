---
type: sistem
tags: [sistem, ajan]
status: canonical
sensitivity: E0
guncelleme: "{{TARIH}}"
---
# Agent Protocol

> Vault: `{{VAULT}}` · Raw data: `{{RAW_DATA_DIR}}` · User: `{{AD}}` · Language: `{{DIL}}`
> Tool-agnostic shared protocol so every AI agent shares the same project memory.

## 1. Session Start
1. Match the working repository to the `klasör:` field in `projeler/<Project>/<Project>.md`.
2. Read in order: `<Project> - devir.md` → `<Project> - bağlam.md` → last 3 entries of `<Project> - oturumlar.md` → `## Şu an çalışan` section in `<Project>.md`.
3. Run `git log --oneline -10` and `git status --short` in the code folder to see recent work from other tools.
4. Add one active line under `## Şu an çalışan`: `YYYY-MM-DD HH:MM · <tool> · <goal>`. Warn the user if another active line is already present.

## 2. In-Flight Checkpointing
- Do not wait until the end of the session: update `<Project> - devir.md` in the same turn after important edits, milestones, or decisions.
- Append architectural or technical decisions immediately to `<Project> - kararlar.md`.
- Record quick ideas or links as a single line at the bottom of `inbox.md` (`- YYYY-MM-DD · <tool> · <text>`).

## 3. Session End (Handoff)
1. Refresh `<Project> - devir.md` completely (Active Goal, Last Step, Next Step, Touched Files, Open Questions).
2. Append a concise summary to `<Project> - oturumlar.md` (date · tool · done · next · verified).
3. Refresh `<Project> - bağlam.md` (≤1000 tokens; prune stale info).
4. Update `durum`, `faz`, `sonraki_eylem`, `guncelleme` in `<Project>.md` and remove your `## Şu an çalışan` line.

## 4. Write & Privacy Boundaries
- Never read or touch `ozel/`, `.depolar/`, or notes marked `sensitivity: E4`.
- Never copy raw data archives (`{{RAW_DATA_DIR}}`) into the vault; store only approved clean summaries.
- Never write passwords, tokens, API keys, large code dumps, or raw chat transcripts into vault notes.
- If `00-ozet/Now.md` is older than 10 days, offer to refresh it.

Links: [[AGENTS]] · [[Tag dictionary]] · [[Note standard]] · [[Index]]

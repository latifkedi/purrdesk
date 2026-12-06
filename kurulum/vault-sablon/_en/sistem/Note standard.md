---
type: sistem
tags: [sistem, kurallar, gizlilik]
status: canonical
sensitivity: E0
guncelleme: "{{TARIH}}"
---
# Note Standard

> Frontmatter schema, lifecycle (`status`), and sensitivity (`E0`–`E4`) rules for all vault notes.

## 1. Standard Frontmatter
```yaml
---
type: not
tags: [not]
status: draft
sensitivity: E1
allow_external_ai: false
guncelleme: "YYYY-MM-DD"
---
```

## 2. Sensitivity Levels (`sensitivity`: E0–E4)
| Level | Meaning | Local UI | External AI |
|---|---|---|---|
| **E0** | Public / template / shareable | Visible | Allowed (if `allow_external_ai: true`) |
| **E1** | Low sensitivity (general technical note) | Visible | Allowed (if `allow_external_ai: true`) |
| **E2** | Personal work / project note | Visible | Closed by default |
| **E3** | Personal profile / private context (e.g. `About me.md`) | Visible | Closed (`allow_external_ai: false`) |
| **E4** | Highly sensitive (`ozel/`, health, finance, family) | **Hidden** | **Forbidden** |

- **Fail-closed rule:** Any note with missing, malformed, or ambiguous `sensitivity` is treated as **E4 (hidden)**.
- `ozel/` and `.depolar/` are always hidden regardless of file contents.

## 3. Lifecycle (`status`)
- `raw`: Unprocessed raw text or clip.
- `extracted`: Locally parsed and user-approved source summary.
- `draft`: Work in progress awaiting review.
- `verified`: Reviewed and confirmed by the user.
- `canonical`: Authoritative single source of truth.
- `superseded`: Replaced by a newer note.
- `archived`: Retired or moved under `09-arsiv/`.

## 4. File Naming
- Project workspace: `<Project>.md`, `<Project> - devir.md`, `<Project> - bağlam.md`, `<Project> - kararlar.md`, `<Project> - oturumlar.md`.
- Additional technical notes: `<Project> - <topic>.md`.
- Always use ISO-8601 dates (`YYYY-MM-DD`).

Links: [[AGENTS]] · [[Tag dictionary]] · [[AJAN-TALIMATI]]

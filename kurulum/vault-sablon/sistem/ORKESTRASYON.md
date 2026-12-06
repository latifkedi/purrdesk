---
type: sistem
tags: [sistem, ajan]
status: canonical
sensitivity: E0
allow_external_ai: true
guncelleme: "{{TARIH}}"
---
# Orkestrasyon / Agent Orchestration (Detect + Configure)

> Vault: `{{VAULT}}` · Kullanıcı / User: `{{AD}}` · Dil / Language: `{{DIL}}`
> Yetenek dosyası / Capabilities file: `data/kurulum/capabilities.json` (yalnız yerel araç tespiti; sır veya anahtar içermez / local CLI detection only; contains no secrets or keys).

---

## TR — Genel Şef ve Çoklu Ajan Akışı

### 1. Algıla + Yapılandır (Detect + Configure)
- Sabit bir araç, model veya ücretli/ücretsiz API havuzu zorunlu değildir.
- Uygulama yerel `PATH` üzerindeki kurulu araçları (`claude`, `codex`, `agy`, `gemini`, `ollama`, `git`, `gh`) sır okumadan algılar ve `data/kurulum/capabilities.json` dosyasına yazar.
- İş akışı sabit model adları yerine **5 soyut rol** üzerinden yürür:
  - `scout`: Hızlı salt-okunur keşif, kod tabanı/belge taraması ve bilgi toplama.
  - `builder`: Ana kod yazımı, düzeltme ve birim/entegrasyon testi geliştirme.
  - `architect`: Zor tasarım kararları, mimari planlama ve uç nokta analizi.
  - `reviewer`: Saldırgan bağımsız denetçi (mümkünse `builder` rolünden farklı bir araç veya ayrı oturum).
  - `bulk-e0`: Yalnız `E0–E1` duyarlılıktaki toplu metin, özetleme veya sınıflandırma işleri (tercihen yerel model).
- **Tek araca zarif düşüş (Graceful Degradation):** Makinede yalnızca tek bir yapay zekâ CLI'ı kuruluysa tüm soyut roller otomatik olarak o araca düşer; `reviewer` rolü ayrı oturum yalıtımıyla yürütülür. Hiç yapay zekâ CLI'ı yoksa sistem çökmeden rehberli/elle kipte çalışır.

### 2. Mühendislik Akışı (Pipeline)
1. **Keşif (`scout`):** Mevcut kod, testler, sınırlar ve uç noktalar salt-okunur incelenir.
2. **Tasarım (`architect`):** Küçük, doğrulanabilir paketlere bölünür; ortak dosya çakışmaları ve kabul ölçütleri netleştirilir.
3. **İzole Worktree Yazımı (`builder`):** Her iş paketi kendi `git worktree` dalında (`paket/<ad>`) geliştirilir; ana dala (`main`/`master`) doğrudan yazılmaz.
4. **Saldırgan Bağımsız Denetim (`reviewer`, ≤3 tur):** Yazan ajan kendi işini onaylamaz; denetçi güvenlik, uç nokta, gizlilik ve test gevşetmesi arar (en fazla 3 düzeltme turu; çözülmezse kullanıcıya sorulur).
5. **Doğrulama ve Canlı Kayıt:** Tüm testler ve yayın/iz kapıları yeşil olmadan iş tamamlanmış sayılmaz; önemli her adımda `projeler/<Proje>/<Proje> - devir.md` güncellenir.

### 3. Gizlilik ve Duyarlılık Kapısı (E0–E4)
- `E0` (Açık) ve `E1` (Genel): Herhangi bir araç veya `bulk-e0` katmanı işleyebilir.
- `E2` (Proje/İç) ve `E3` (Kişisel Özet): Varsayılan `allow_external_ai: false`; açık kullanıcı izni olmadan harici/üçüncü taraf havuzlara gönderilmez.
- `E4` (Özel — `ozel/`, `.depolar/`, sırlar, etiketsiz notlar): **Fail-closed kapalıdır.** Ajanlar okumaz, yazmaz, loglamaz ve dışa aktarmaz.

### 4. Otonomi ve Git Politikası (Güvenli Varsayılanlar)
- **Git varsayılanı:** **Yerel commit + kullanıcı onaylı push** (`local_commit_confirm_push`). Varsayılan olarak asla otomatik `git push` veya `force-push` yapılmaz.
- **Otonomi kipleri:**
  - `supervised` (Denetimli): Her önemli adımda kullanıcı onayı.
  - `semi_autonomous` (Yarı-otonom — **varsayılan**): Plan onaylı, yerel worktree içinde uygulama ve test serbest, push/yıkıcı işlem onaylı.
  - `chief` (Şef Modu — yalnız açık kullanıcı seçimiyle): Kota eşiğine kadar (varsayılan %90) iş paketlerini otonom yürütür, eşikte canlı devir notunu mühürler.

---

## EN — Generic Chief & Multi-Agent Workflow

### 1. Detect + Configure
- No fixed vendor, model name, or external API pool is required.
- The application detects locally installed CLIs on `PATH` (`claude`, `codex`, `agy`, `gemini`, `ollama`, `git`, `gh`) without reading any secrets or credentials, and writes `data/kurulum/capabilities.json`.
- Orchestration maps work to **5 abstract roles** instead of hardcoded model names:
  - `scout`: Fast read-only discovery, codebase/document scanning, and context gathering.
  - `builder`: Primary implementation, fixes, and unit/integration tests.
  - `architect`: Complex design decisions, architecture planning, and edge-case analysis.
  - `reviewer`: Adversarial independent audit (preferably a different CLI/model family or an isolated session from `builder`).
  - `bulk-e0`: Bulk text/classification tasks strictly limited to `E0–E1` non-sensitive data (preferring local models when available).
- **Graceful Degradation:** When only a single AI CLI is installed, all abstract roles fall back to that CLI (with session isolation for `reviewer`). When no AI CLI is installed, the system runs cleanly in manual/guided mode without crashing.

### 2. Engineering Pipeline
1. **Discovery (`scout`):** Read-only inspection of existing code, tests, boundaries, and edge cases.
2. **Design (`architect`):** Split work into small, verifiable units with explicit acceptance criteria and shared-file boundaries.
3. **Isolated Worktree Implementation (`builder`):** Implement each package in its own `git worktree` branch; never edit `main`/`master` directly.
4. **Adversarial Independent Audit (`reviewer`, ≤3 rounds):** The author never self-approves; an independent reviewer checks security, edge cases, privacy, and test integrity (at most 3 fix rounds; escalate to the user if unresolved).
5. **Verification & Live Checkpointing:** Work is only complete when tests and leak/secret gates are green; update `projeler/<Project>/<Project> - devir.md` after each meaningful milestone.

### 3. Privacy & Sensitivity Gate (E0–E4)
- `E0` (Public) and `E1` (General): Safe for any configured tool or `bulk-e0`.
- `E2` (Internal/Project) and `E3` (Personal Summary): `allow_external_ai: false` by default; never sent to third-party external pools without explicit consent.
- `E4` (Private — `ozel/`, `.depolar/`, secrets, unlabeled notes): **Fail-closed blocked.** Agents never read, write, log, or export E4 material.

### 4. Autonomy & Git Policy (Safe Defaults)
- **Default Git Policy:** **Local commit + approval-gated push** (`local_commit_confirm_push`). Never run automatic `git push` or `force-push` by default.
- **Autonomy Modes:**
  - `supervised`: User approval before every major step.
  - `semi_autonomous` (**default**): Plan approved upfront; local worktree edits and tests autonomous; push and destructive actions require explicit approval.
  - `chief` (opt-in only): Autonomous execution up to the configured quota threshold (default 90%), sealing live handoff notes before stopping.

# Masa — Claude Code Hook Kurulumu (P11)

Masa, Claude Code oturumlarının durumunu (`starting`, `running`, `tool`, `permission`, `your_turn`, `error`, `ended`, `interrupted`) terminal çıktısından tahmin etmez; doğrudan Claude Code hook olaylarıyla kanıtlı olarak izler (Plan §4.6, K7, K17).

> **Önemli:** `~/.claude/settings.json` dosyası ajanlar tarafından otomatik değiştirilmez. Kurulum yalnız kullanıcının onayıyla aşağıdaki komutla yapılır.

## 1. Mimari ve Güvenlik

- **Köprü Betiği:** `tools/masa_hook.py`
  - Yalnız Python standart kütüphanesini (`http.client`) kullanır; proxy araması yapmaz.
  - `data/runtime/daemon.json` dosyasından daemon portunu ve oturum token'ını okur (`X-Masa-Token` başlığıyla gönderir; token günlüğe yazılmaz).
  - Masa terminallerinde otomatik tanımlanan `MASA_TERMINAL_ID`, `MASA_LAUNCH_ID`, `MASA_PROJECT_ID` ortam değişkenlerini üst bilgi (`X-Masa-Terminal-Id` vb.) olarak iletir. Bu sayede Masa içindeki oturumlar `confidence: "certain"`, Masa dışında açılanlar `confidence: "external"` ("dış oturum") olarak sınıflandırılır.
  - Toplam bağlantı zaman aşımı **80 ms**'dir. Daemon kapalıysa veya yanıt vermezse sessizce `{}` döndürüp `0` koduyla çıkar; Claude Code akışı **asla durmaz veya gecikmez**.
- **Daemon Ucu:** `POST http://127.0.0.1:<port>/hook/claude` (port kullanıcı başına otomatik; `data/runtime/daemon.json`. Port bilinmiyorsa token hiçbir porta gönderilmez.)
  - Token doğrulaması (`X-Masa-Token` veya `Authorization: Bearer`) zorunludur; eksik/yanlış token `401` döner.
  - Gövde sınırı **64 KiB**'dır (`413`).
  - Yalnız güvenli üst veri (`tool_name`, `tool_use_id`, `agent_id`, `agent_type`, `source`, `reason`, `trigger`) alınır; **prompt metni, araç girdisi/çıktısı ve dosya yolları kaydedilmez** (§4.8).
  - Her geçerli istekte kuyruğa atılır ve anında `200 {}` döner; yanıt içinde Claude'un izin veya tur akışını etkileyecek hiçbir alan bulunmaz.

## 2. Kurulum (Onay Sonrası)

Mevcut `~/.claude/settings.json` dosyasının yedeğini (`settings.json.masa.bak`) alarak ve mevcut OMC/kullanıcı hook'larına dokunmadan Masa hook'larını eklemek için:

```powershell
python C:\Users\kullanici\Documents\code\masa\tools\masa_hook.py --install
```

Betik her olay (`SessionStart`, `UserPromptSubmit`, `PreToolUse`, `PostToolUse`, `PostToolUseFailure`, `PermissionRequest`, `Notification`, `Stop`, `StopFailure`, `SubagentStart`, `SubagentStop`, `PreCompact`, `PostCompact`, `SessionEnd`) altına şu kaydı ekler:

```json
{
  "hooks": [
    {
      "type": "command",
      "command": "python \"C:\\Users\\kullanici\\Documents\\code\\masa\\tools\\masa_hook.py\"",
      "async": true,
      "timeout": 2
    }
  ]
}
```

### Alternatif: Doğrudan HTTP Hook Yapılandırması

Ortam değişkenlerinin (`MASA_TOKEN`, `MASA_TERMINAL_ID`, `MASA_LAUNCH_ID`, `MASA_PROJECT_ID`) `allowedEnvVars` ile başlığa aktarıldığı kurulumlarda `http` hook türü de kullanılabilir:

```json
{
  "type": "http",
  "url": "http://127.0.0.1:<daemon.json port>/hook/claude",
  "headers": {
    "X-Masa-Token": "$MASA_TOKEN",
    "X-Masa-Terminal-Id": "$MASA_TERMINAL_ID",
    "X-Masa-Launch-Id": "$MASA_LAUNCH_ID",
    "X-Masa-Project-Id": "$MASA_PROJECT_ID"
  },
  "allowedEnvVars": [
    "MASA_TOKEN",
    "MASA_TERMINAL_ID",
    "MASA_LAUNCH_ID",
    "MASA_PROJECT_ID"
  ],
  "timeout": 2,
  "onFailure": "continue"
}
```

## 3. Kaldırma

Diğer hook kayıtlarına dokunmadan yalnız Masa'nın eklediği kayıtları silmek için:

```powershell
python C:\Users\kullanici\Documents\code\masa\tools\masa_hook.py --uninstall
```

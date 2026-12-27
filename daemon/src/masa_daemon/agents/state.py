"""Ajan durum makinesi: saf fonksiyon (durum, olay) → (yeni durum, dikkat). Plan §4.6, K7, K17.

Zaman, sıra, süreç ve terminal bilgisi dışarıda (registry) tutulur; burada yalnız geçiş kuralı vardır.
Yanlış "izin bekliyor" / "sıra sende" vermemek için kurallar dar tutulur:
- Bildirimden gelen izin isteği yalnız bir araç sürerken (`tool`) geçerlidir; geç gelen bildirim turu bozmaz.
- Alt ajanın araç olayları ana ajanın durumunu değiştirmez (izin isteği hariç: onu da kullanıcı onaylar).
- Kapanmış/kesilmiş oturuma geç gelen olay durumu diriltmez; yalnız yeni `session.start` diriltir.
"""

from .. import protocol as p

ATTENTION: frozenset[str] = frozenset({"permission", "your_turn", "error"})
FINAL: frozenset[str] = frozenset({"ended", "interrupted"})


def _next(s: p.AgentState, kind: p.AgentEventKind, d: dict) -> p.AgentState:
    if s in FINAL:
        return "starting" if kind == "session.start" else s
    sub = bool(d.get("agent_id"))
    match kind:
        case "session.start":
            # sıkıştırma sonrası yeniden başlama turun ortasında olabilir: süren durum korunur
            return s if d.get("source") == "compact" and s != "unknown" else "starting"
        case "session.end":
            return "ended"
        case "prompt":
            return "running"
        case "turn.error":
            return "error"
        case "tool.start":
            if s == "permission" and d.get("_permission_fresh"):
                return s  # izinle aynı anda çıkan PreToolUse geç geldi: hook'lar ayrı süreçlerdir, sıraları garanti değil
            # your_turn / error sonrası geç gelen PreToolUse (Stop önce, PreToolUse sonra) durumu bozmaz
            return "tool" if not sub and s in ("starting", "running", "tool", "permission", "unknown") else s
        case "tool.end" | "tool.error":
            if s == "permission":
                if d.get("_permission_other"):
                    return s  # yan yana çalışan başka bir araç bitti; izin isteyen araç hâlâ bekliyor
                # Sahibi bilinen izni yalnız sahibi ya da ana ajan çözer. Sahibi bilinmiyorsa (izin olayında agent_id
                # yok) alt ajan da çözer; yalnız izinden sonra doğan alt ajan (`_permission_later`) isteyen olamaz.
                owner = d.get("_permission_owner")
                if sub and (d.get("_permission_later") or (owner is not None and owner != d.get("agent_id"))):
                    return s
                return "running"
            return "running" if not sub and s in ("tool", "starting", "unknown") else s
        case "permission.request":
            allowed = ("tool", "permission") if d.get("via") == "notification" \
                else ("running", "tool", "permission", "unknown")
            return "permission" if s in allowed else s
        case "waiting.user":
            return "your_turn" if not sub and s in ("running", "tool", "permission", "your_turn", "unknown") else s
        case "turn.end":
            return s if sub or s == "error" else "your_turn"
    return s  # subagent.*, compact: durum değişmez (sayaç registry'de)


def step(state: p.AgentState, kind: p.AgentEventKind,
         detail: dict | None = None) -> tuple[p.AgentState, bool | None]:
    """Yeni durum ve dikkat: True = dikkat yeni kalktı, False = indi, None = değişmedi."""
    new = _next(state, kind, detail or {})
    if new == state:
        return state, None
    return new, new in ATTENTION

"""En küçük panel: ayardaki mesaj + koşu sayacı (önceki veriden)."""


def collect(ctx):
    prev = ctx.previous if isinstance(ctx.previous, dict) else {}
    return {"mesaj": str(ctx.settings.get("mesaj", "Merhaba")), "sayac": int(prev.get("sayac", 0)) + 1}

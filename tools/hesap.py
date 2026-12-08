"""Masa çoklu AI hesabı yardımcı aracı (P17).

Yeni hesap profil dizini hazırlar, paylaşılan öğeleri bağlar (kimlik/oturum verilerini
kesinlikle dışlar), giriş yönergesini ve masa.local.toml bloğunu yazdırır.

Kullanım:
  python tools/hesap.py ekle --tool claude --id hesap2 [--label "Hesap 2"] [--dry-run]
  python tools/hesap.py ekle-api --provider openai [--label "Okul"] [--base-url URL] [--budget 20]   (anahtar stdin'den/gizli istemden okunur; argümana yazılmaz)
  python tools/hesap.py liste [--root YOL]
  python tools/hesap.py sil --id hesap2 [--root YOL]              (yalnız TOML bloğu; dizin silinmez)
  python tools/hesap.py adlandir --id hesap2 --label "Okul" [--root YOL]

Çalışan daemon değişikliği yeniden başlayınca görür; arayüzden (Ayarlar) yapılan değişiklik hemen yüklenir.
"""

from __future__ import annotations

import argparse
import getpass
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "daemon" / "src"))

from masa_daemon import accounts as accmod  # noqa: E402
from masa_daemon.accounts import (  # noqa: E402,F401  (testler ve eski çağrılar için yeniden dışa aktarım)
    FORBIDDEN_ITEMS,
    SHARED_DIRS,
    SHARED_FILES,
    VALID_TOOLS,
    AddResult,
    LinkAction,
    add_account,
    list_accounts,
    remove_account,
    rename_account,
)


def _print_add(res: AddResult) -> None:
    prefix = "[DRY-RUN] " if res.dry_run else ""
    print(f"{prefix}Hesap hazırlanıyor: tool={res.tool} id={res.account_id} label={res.label}")
    if res.target_dir is not None:
        print(f"Hedef dizin: {res.target_dir}")
    if res.source_dir is not None:
        print(f"Kaynak dizin: {res.source_dir}")
    for act in res.actions:
        extra = f" ({act.mode})" if act.mode else ""
        print(f"  - {act.name} [{act.kind}]: {act.status}{extra}")
    if res.excluded_present:
        print("Dışlanan (asla bağlanmayan/kopyalanmayan) öğeler: " + ", ".join(res.excluded_present))
    print("\nGiriş yönergesi:")
    for i, step in enumerate(res.login_instructions, 1):
        print(f"  {i}. {step}")
    print("\nmasa.local.toml bloğu:\n")
    print(res.toml_block)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Masa çoklu AI hesabı yönetimi")
    sub = ap.add_subparsers(dest="subcmd", required=True)

    ekle = sub.add_parser("ekle", help="Yeni AI hesabı dizini ve yapılandırma bloğu oluştur")
    ekle.add_argument("--tool", required=True, choices=VALID_TOOLS, help="Araç türü")
    ekle.add_argument("--id", required=True, dest="acc_id", help="Hesap kimliği (ör. hesap2)")
    ekle.add_argument("--label", help="Arayüzde görünecek kısa ad")
    ekle.add_argument("--order", type=int, default=2, help="Sıra numarası (varsayılan 2)")
    ekle.add_argument("--home", type=Path, help="Ev dizini geçersiz kılma (test amaçlı)")
    ekle.add_argument("--source", type=Path, help="Kaynak .claude dizini")
    ekle.add_argument("--target", type=Path, help="Hedef hesap dizini")
    ekle.add_argument("--dry-run", action="store_true", help="Diske yazmadan planı göster")

    api = sub.add_parser("ekle-api", help="Kendi LLM API anahtarını ekle (anahtar yalnız Windows Credential Manager'a yazılır)")
    api.add_argument("--provider", required=True,
                     choices=("openai", "anthropic", "gemini", "openrouter", "groq", "mistral", "deepseek", "custom"))
    api.add_argument("--label", help="Arayüzde görünecek kısa ad")
    api.add_argument("--base-url", dest="base_url", help="Yalnız custom: OpenAI uyumlu adres (https://...)")
    api.add_argument("--budget", type=float, help="Aylık bütçe (USD); boş = uyarısız")
    api.add_argument("--root", type=Path, default=ROOT, help="Depo kökü")

    liste = sub.add_parser("liste", help="Tanımlı hesapları listele")
    liste.add_argument("--root", type=Path, default=ROOT, help="Depo kökü")
    liste.add_argument("--dry-run", action="store_true", help="Salt-okunur listeleme (varsayılan)")

    sil = sub.add_parser("sil", help="Hesabın masa.local.toml bloğunu kaldır (dizin silinmez; Ana silinemez)")
    sil.add_argument("--id", required=True, dest="acc_id", help="Hesap kimliği")
    sil.add_argument("--root", type=Path, default=ROOT, help="Depo kökü")

    adlandir = sub.add_parser("adlandir", help="Hesabın etiketini değiştir")
    adlandir.add_argument("--id", required=True, dest="acc_id", help="Hesap kimliği")
    adlandir.add_argument("--label", required=True, help="Yeni etiket (en çok 40 karakter)")
    adlandir.add_argument("--root", type=Path, default=ROOT, help="Depo kökü")

    args = ap.parse_args(argv)
    if args.subcmd in ("sil", "adlandir"):
        try:
            if args.subcmd == "sil":
                remove_account(args.root.resolve(), args.acc_id)
                print(f"Silindi: {args.acc_id} (hesap dizini yerinde bırakıldı)")
            else:
                rename_account(args.root.resolve(), args.acc_id, args.label)
                print(f"Yeniden adlandırıldı: {args.acc_id} -> {args.label.strip()}")
        except (ValueError, OSError) as exc:
            sys.stderr.write(f"Hata: {exc}\n")
            return 1
        return 0
    if args.subcmd == "ekle-api":
        try:
            raw = getpass.getpass("API anahtarı (görünmez): ") if sys.stdin.isatty() else sys.stdin.readline()
            acc_id, _, warns = accmod.add_api_account(args.root.resolve(), args.provider, args.label, args.base_url,
                                                      args.budget, raw)
        except (ValueError, OSError) as exc:
            sys.stderr.write(f"Hata: {exc}\n")
            return 1
        print(f"API hesabı eklendi: {acc_id} ({args.provider}); anahtar Credential Manager'da, toml'da yok.")
        for w in warns:
            print(f"Uyarı: {w}")
        print("İlk kullanımdan önce Purrdesk > Ayarlar > Hesaplar'dan ücretli kullanım onayı ver.")
        return 0
    if args.subcmd == "ekle":
        try:
            res = add_account(
                args.tool,
                args.acc_id,
                label=args.label,
                order=args.order,
                home=args.home,
                source=args.source,
                target=args.target,
                dry_run=args.dry_run,
            )
        except (ValueError, OSError) as exc:
            sys.stderr.write(f"Hata: {exc}\n")
            return 1
        _print_add(res)
        return 0

    rows = list_accounts(args.root)
    if not rows:
        print("Tanımlı hesap yok (masa.local.toml içinde [[accounts]] bulunamadı).")
        return 0
    for r in rows:
        keys = ", ".join(r["env_keys"]) if r["env_keys"] else "varsayılan (ortam değişkensiz)"
        print(f"{r['order']}. {r['id']} ({r['tool']}) · {r['label']} · {keys}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

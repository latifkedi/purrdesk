// v0.4 P5: Tanışma reddedilirken nötr, kısa ve dürüst bilgi uyarısı (baskı yok; kapatıp devam edilebilir).
import { closeTanismaDismissWarning, confirmDismissTanisma } from "../../app/actions/tanismaActions";
import { useStore } from "../../lib/store";
import { tanismaCopy } from "../../metin/en";
import { Button, Dialog } from "../ui";
import type { TanismaLang } from "./tanismaLogic";

/** Gövde + düğmeler (diyalogdan ayrı: sunucu tarafı render testi için). "Sihirbaza Dön" ilk düğme: açılışta odak güvenli seçenekte. */
export function DismissWarningContent({ lang }: { lang: TanismaLang }) {
  const copy = tanismaCopy(lang);
  return (
    <>
      <div className="dialog-body stack" data-testid="tanisma-uyari">
        <span className="meta">{copy.uyariAciklama}</span>
        <ul className="tanisma-uyari-liste">
          {copy.uyariMaddeler.map((m) => <li key={m} className="meta">{m}</li>)}
        </ul>
      </div>
      <div className="dialog-actions">
        <Button variant="primary" onClick={closeTanismaDismissWarning}>{copy.uyariDon}</Button>
        <Button variant="ghost" onClick={() => void confirmDismissTanisma()}>{copy.uyariKapat}</Button>
      </div>
    </>
  );
}

export function DismissWarningDialog({ lang }: { lang: TanismaLang }) {
  const open = useStore((s) => s.tanismaDismissWarningOpen);
  return (
    <Dialog open={open} onClose={closeTanismaDismissWarning} title={tanismaCopy(lang).uyariBaslik} className="tanisma-uyari">
      <DismissWarningContent lang={lang} />
    </Dialog>
  );
}

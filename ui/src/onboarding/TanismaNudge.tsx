// v0.4 P5: göze batmayan, kapatılabilir Tanışma çağrısı (v0.3'ten yükseltene bir kez davet; yarım kalana "Devam et").
import { markTanismaInviteSeen, openImporter, openTanisma } from "../app/actions";
import { Button } from "../components/ui";
import { tanismaCopy } from "../metin/en";

export function TanismaNudge({
  kind,
  onHide,
  lang = "tr",
}: {
  kind: "gentle_invite" | "resume_banner";
  onHide(): void;
  lang?: "tr" | "en";
}) {
  const c = tanismaCopy(lang);
  const invite = kind === "gentle_invite";
  const hide = () => {
    if (invite) void markTanismaInviteSeen();
    onHide();
  };
  return (
    <section
      className="tanisma-nudge"
      role="region"
      aria-label={invite ? c.davetKartBaslik : c.devamKartBaslik}
      data-testid={invite ? "tanisma-davet" : "tanisma-devam"}
    >
      <strong className="tanisma-nudge-title">{invite ? c.davetKartBaslik : c.devamKartBaslik}</strong>
      <span className="meta">{invite ? c.davetKartAciklama : c.devamKartAciklama}</span>
      <div className="tanisma-nudge-actions">
        <Button variant="primary" onClick={() => { hide(); openTanisma({ intent: "resume" }); }}>{invite ? c.davetKartBaslat : c.devamKartDugme}</Button>
        {invite && <Button onClick={() => { hide(); openImporter(); }}>{c.davetKartVeri}</Button>}
        <Button variant="ghost" onClick={hide}>{c.simdiDegil}</Button>
      </div>
    </section>
  );
}

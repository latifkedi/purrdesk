// Paneller sayfasındaki Fikirler kartı özeti: durumlara göre sayı. Veriyi kart görününce bir kez yükler,
// `ideas.changed` olayıyla canlı tazelenir.
import { useEffect } from "react";
import { IDEA_STATUS_LABEL, ideaKey, useIdeas } from "../../lib/ideas";
import { TR } from "../../metin/tr";

export function IdeasSummary() {
  const ideas = useIdeas((s) => s.ideas);
  const loaded = useIdeas((s) => s.loaded);
  const load = useIdeas((s) => s.load);
  useEffect(() => { void load(); }, [load]);
  const brewing = ideas.filter((i) => i.status === "demleniyor");
  return (
    <>
      <div className="panel-stat">
        {loaded ? brewing.length : "…"}
        <small>{IDEA_STATUS_LABEL.demleniyor.toLocaleLowerCase("tr-TR")} · {TR.fikir.ozetToplam(ideas.length)}</small>
      </div>
      <div className="panel-list">
        {brewing.slice(0, 2).map((i) => (
          <span className="row" key={ideaKey(i)} title={i.title}><span className="task-line">{i.title}</span></span>
        ))}
        {loaded && ideas.length === 0 && <span className="meta faint">{TR.fikir.ozetBos}</span>}
      </div>
    </>
  );
}

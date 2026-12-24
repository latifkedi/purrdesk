// P32: terminalde geriye doğru arama çubuğu (Ctrl+F). Canlı tampon (kaydırma geçmişi dahil) anında aranır;
// "Kayıtta ara" diske kaydedilmiş çıktıyı arar, sonuç salt okunur görüntüleyicide açılır.
import { ChevronDown, ChevronUp, X } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { client } from "../app/connection";
import { Button } from "../components/ui";
import type { TermlogHit } from "../lib/protocol.gen";
import { stepIndex, clock, yesterday } from "../lib/termlog";
import type { Match } from "../lib/termlog";
import { useStore } from "../lib/store";
import { TR } from "../metin/tr";
import { gotoMatch, searchBuffer } from "./find";
import type { PooledTerm } from "./termPool";

export function TermFind({ inst, terminalId, projectId, profile, hidden, onClose }: {
  inst: PooledTerm; terminalId: string; projectId: string | null; profile: string; hidden: boolean; onClose(): void;
}) {
  const [query, setQuery] = useState("");
  const [matches, setMatches] = useState<Match[]>([]);
  const [idx, setIdx] = useState(-1);
  const [hits, setHits] = useState<TermlogHit[] | null>(null);
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  const idxRef = useRef(-1);
  const term = inst.term;

  useEffect(() => { input.current?.focus(); input.current?.select(); }, []);
  useEffect(() => () => term.clearSelection(), [term]);

  const run = (q: string, dir: 1 | -1 | 0) => {
    const found = searchBuffer(term, q);
    setMatches(found);
    // Geriye doğru arama: yazarken en yeni eşleşmeye atlar; Enter daha eskiye, Shift+Enter daha yeniye gider
    let next = -1;
    if (found.length) {
      next = dir === 0 ? found.length - 1 : stepIndex(idxRef.current, found.length, dir);
      gotoMatch(term, found[next]);
    } else term.clearSelection();
    idxRef.current = next;
    setIdx(next);
  };

  const onChange = (q: string) => { setQuery(q); setHits(null); setFailed(false); idxRef.current = -1; run(q, 0); };
  const onKey = (e: React.KeyboardEvent) => {
    if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); onClose(); }
    else if (e.key === "Enter") { e.preventDefault(); run(query, e.shiftKey ? 1 : -1); }
  };

  const searchDisk = async () => {
    if (!query.trim()) return;
    setBusy(true);
    setFailed(false);
    try {
      const r = await client.request("termlog.search", { query, terminal_id: terminalId, limit: 30 });
      setHits(r.hits);
    } catch {
      setHits(null); // "eşleşme yok" demek yanlış olur: hiç aranamadı
      setFailed(true);
    } finally {
      setBusy(false);
    }
  };
  const openHit = (h: TermlogHit) => {
    useStore.getState().set({ termlogViewer: { terminalId: h.terminal_id, projectId, profile, seq: h.seq, query } });
  };
  const openYesterday = () => {
    useStore.getState().set({ termlogViewer: { terminalId: null, projectId, profile, day: yesterday(Date.now()) } });
  };

  return (
    <div className="term-find" role="search" onKeyDown={onKey}>
      <div className="term-find-row">
        <input ref={input} className="input term-find-input" aria-label={TR.kayit.araEtiket} placeholder={TR.kayit.araYerGeri}
          value={query} onChange={(e) => onChange(e.target.value)} />
        <span className="term-find-count" aria-live="polite">
          {query.trim() ? (matches.length ? TR.kayit.sayac(idx + 1, matches.length) : TR.kayit.eslesmeYok) : ""}
        </span>
        <Button variant="ghost" aria-label={TR.kayit.onceki} title={TR.kayit.onceki} onClick={() => run(query, -1)}><ChevronUp size={14} /></Button>
        <Button variant="ghost" aria-label={TR.kayit.sonraki} title={TR.kayit.sonraki} onClick={() => run(query, 1)}><ChevronDown size={14} /></Button>
        <Button variant="ghost" aria-label={TR.kayit.kapat} title={TR.kayit.kapat} onClick={onClose}><X size={14} /></Button>
      </div>
      <div className="term-find-row">
        <Button disabled={hidden || busy || !query.trim()} title={TR.kayit.kayittaAraIpucu} onClick={() => void searchDisk()}>{TR.kayit.kayittaAra}</Button>
        <Button disabled={hidden} title={TR.kayit.dunkuIpucu} onClick={openYesterday}>{TR.kayit.dunku}</Button>
        {hidden && <span className="term-find-note">{TR.kayit.gizliKayitYok}</span>}
      </div>
      {busy && <div className="term-find-note">{TR.kayit.araniyor}</div>}
      {failed && !busy && <div className="term-find-note" role="alert">{TR.kayit.kayitHata}</div>}
      {hits !== null && !busy && (
        hits.length === 0 ? (
          <div className="term-find-note">{TR.kayit.kayitSonucYok}</div>
        ) : (
          <ul className="term-find-hits" aria-label={TR.kayit.kayitSonuc}>
            {hits.map((h, i) => (
              <li key={i}>
                <button type="button" className="term-find-hit" onClick={() => openHit(h)}>
                  <span className="mono">{clock(h.start_ms)}</span>
                  <span className="term-find-line">{h.line}</span>
                </button>
              </li>
            ))}
          </ul>
        )
      )}
    </div>
  );
}

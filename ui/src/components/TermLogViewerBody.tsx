// P32: terminal kaydı görüntüleyici gövdesi (xterm lazy chunk içinde yüklenir).
import { FitAddon } from "@xterm/addon-fit";
import { Terminal } from "@xterm/xterm";
import "@xterm/xterm/css/xterm.css";
import { useEffect, useRef, useState } from "react";
import { client } from "../app/connection";
import type { TermlogChunk, TermlogRecording, TermlogSegment } from "../lib/protocol.gen";
import { b64ToBytes, dayLabel, recordingInRange, segmentInRange, segmentLabel, stepIndex, TERMLOG_PAGE } from "../lib/termlog";
import type { Match, TermlogViewerTarget } from "../lib/termlog";
import { TR } from "../metin/tr";
import { gotoMatch, searchBuffer } from "../terminal/find";
import { readTheme } from "../terminal/termPool";
import { Button, EmptyState } from "./ui";

const when = (ms: number) => new Date(ms).toLocaleString("tr-TR", { day: "numeric", month: "numeric", hour: "2-digit", minute: "2-digit" });

export function TermLogViewerBody({ target }: { target: TermlogViewerTarget }) {
  const [recs, setRecs] = useState<TermlogRecording[] | null>(null);
  const [recId, setRecId] = useState<string | null>(target.terminalId);
  const [segs, setSegs] = useState<TermlogSegment[] | null>(null);
  const [segIdx, setSegIdx] = useState(0);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [query, setQuery] = useState(target.query ?? "");
  const [matches, setMatches] = useState<Match[]>([]);
  const [mi, setMi] = useState(-1);
  const host = useRef<HTMLDivElement>(null);
  const termRef = useRef<Terminal | null>(null);
  const queryRef = useRef(query);
  useEffect(() => { queryRef.current = query; }, [query]);

  // kayıt listesi (terminal verilmediyse): aynı proje + profil, isteğe bağlı gün süzgeci
  useEffect(() => {
    if (target.terminalId) return;
    let off = false;
    client.request("termlog.list", { project_id: target.projectId ?? undefined, profile: target.profile ?? undefined })
      .then((r) => { if (!off) setRecs(target.day ? r.recordings.filter((x) => recordingInRange(x, target.day!)) : r.recordings); })
      .catch((e: Error) => { if (!off) setError(e.message || TR.kayit.okunamadi); });
    return () => { off = true; };
  }, [target]);

  // seçilen kaydın parçaları
  useEffect(() => {
    if (!recId) return;
    let off = false;
    client.request("termlog.segments", { terminal_id: recId })
      .then((r) => {
        if (off) return;
        const list = target.day ? r.segments.filter((s) => segmentInRange(s, target.day!)) : r.segments;
        setSegs(list);
        const at = target.seq !== undefined ? list.findIndex((s) => s.seq === target.seq) : -1;
        setSegIdx(Math.max(0, at));
      })
      .catch((e: Error) => { if (!off) setError(e.message || TR.kayit.okunamadi); });
    return () => { off = true; };
  }, [recId, target]);

  // salt okunur terminal
  useEffect(() => {
    const el = host.current;
    if (!el) return;
    const { theme, font } = readTheme();
    const term = new Terminal({ theme, fontFamily: font, fontSize: 13, lineHeight: 1.15, disableStdin: true, cursorBlink: false,
      scrollback: 50000, allowTransparency: false });
    const fit = new FitAddon();
    term.loadAddon(fit);
    term.open(el);
    try { fit.fit(); } catch { /* ilk boyama hazır değil */ }
    termRef.current = term;
    return () => { termRef.current = null; term.dispose(); };
  }, [recId]);

  const seg = segs?.[segIdx];
  useEffect(() => {
    const term = termRef.current;
    if (!recId || !seg || !term) return;
    let off = false;
    setLoading(true);
    setError("");
    term.reset();
    void (async () => {
      try {
        let offset: number | null = 0;
        while (offset !== null && !off) {
          const r: TermlogChunk = await client.request("termlog.read", { terminal_id: recId, seq: seg.seq, offset, limit: TERMLOG_PAGE });
          if (off) return;
          await new Promise<void>((done) => term.write(b64ToBytes(r.data_b64), done));
          offset = r.next_offset ?? null;
        }
        if (off) return;
        setLoading(false);
        if (queryRef.current.trim()) {
          const found = searchBuffer(term, queryRef.current);
          setMatches(found);
          setMi(found.length ? 0 : -1);
          if (found.length) gotoMatch(term, found[0]);
        } else { setMatches([]); setMi(-1); term.scrollToBottom(); }
      } catch (e) {
        if (!off) { setError((e as Error).message || TR.kayit.okunamadi); setLoading(false); }
      }
    })();
    return () => { off = true; };
  }, [recId, seg]);

  const step = (dir: 1 | -1) => {
    const term = termRef.current;
    if (!term) return;
    const found = searchBuffer(term, query);
    setMatches(found);
    const next = stepIndex(mi, found.length, dir);
    setMi(next);
    if (next >= 0) gotoMatch(term, found[next]);
  };

  const cur = recs?.find((r) => r.terminal_id === recId);
  if (!recId) {
    return (
      <div className="tlog-body">
        {error && <p className="error-text" role="alert">{error}</p>}
        {recs === null && !error && <p>{TR.kayit.yukleniyor}</p>}
        {recs !== null && recs.length === 0 && <EmptyState title={TR.kayit.kayitYokGun} />}
        {recs !== null && recs.length > 0 && (
          <>
            {target.day && <p className="tlog-meta">{TR.kayit.gun}: {dayLabel(target.day)}</p>}
            <ul className="tlog-recs" aria-label={TR.kayit.kayitlar}>
              {recs.map((r) => (
                <li key={r.terminal_id}>
                  <button type="button" className="tlog-rec" onClick={() => setRecId(r.terminal_id)}>
                    <span className="tlog-rec-title">{r.title}</span>
                    <span className="tlog-meta">{when(r.started_ms)} – {when(r.last_ms)} · {r.live ? TR.kayit.canli : TR.kayit.kapali}</span>
                  </button>
                </li>
              ))}
            </ul>
          </>
        )}
      </div>
    );
  }
  return (
    <div className="tlog-body">
      <div className="tlog-bar">
        <Button variant="ghost" aria-label={TR.kayit.oncekiParca} disabled={!segs || segIdx <= 0} onClick={() => setSegIdx((i) => i - 1)}>‹</Button>
        <select className="input tlog-seg" aria-label={TR.kayit.parca} value={segIdx} onChange={(e) => setSegIdx(Number(e.target.value))}>
          {(segs ?? []).map((s, i) => <option key={s.seq} value={i}>{segmentLabel(s)}</option>)}
        </select>
        <Button variant="ghost" aria-label={TR.kayit.sonrakiParca} disabled={!segs || segIdx >= segs.length - 1} onClick={() => setSegIdx((i) => i + 1)}>›</Button>
        <input className="input tlog-q" aria-label={TR.kayit.araEtiket} placeholder={TR.kayit.araYer} value={query}
          onChange={(e) => setQuery(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); step(e.shiftKey ? -1 : 1); } }} />
        <span className="term-find-count" aria-live="polite">{query.trim() ? (matches.length ? TR.kayit.sayac(mi + 1, matches.length) : TR.kayit.eslesmeYok) : ""}</span>
      </div>
      <div className="tlog-meta">{TR.kayit.salt}{cur ? ` · ${cur.title}` : ""}{loading ? ` · ${TR.kayit.yukleniyor}` : ""}</div>
      {error && <p className="error-text" role="alert">{error}</p>}
      {segs !== null && segs.length === 0 && <EmptyState title={TR.kayit.kayitYokGun} />}
      <div ref={host} className="tlog-term" data-testid="tlog-term" />
    </div>
  );
}

export default TermLogViewerBody;

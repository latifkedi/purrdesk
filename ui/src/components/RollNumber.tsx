// v3: sayaç basamakları değer değişince dikey kayar (kilometre sayacı gibi). Okuyucu için tek metin (aria-label),
// basamak sütunları görsel. Yalnız transform; hareketi azalt açıkken token süresi kısalır ve kayma olmaz.
import { useEffect, useState } from "react";

export function rollDigits(value: number): string[] {
  const n = Number.isFinite(value) ? Math.max(0, Math.trunc(value)) : 0;
  return String(n).split("");
}

const COLUMN = Array.from({ length: 10 }, (_, i) => i);

export function RollNumber({ value }: { value: number }) {
  // İlk çizimde sıfırdan başlar, bir kare sonra gerçek değere kayar (ana ekran açılışındaki tek sayı hareketi).
  const [shown, setShown] = useState(0);
  useEffect(() => {
    const id = setTimeout(() => setShown(value), 16);
    return () => clearTimeout(id);
  }, [value]);
  const target = rollDigits(value);
  const now = rollDigits(shown).join("").padStart(target.length, "0").slice(-target.length).split("");
  return (
    <span className="roll" aria-label={String(value)} role="img">
      {target.map((_, i) => (
        <span className="roll-col" key={target.length - i} aria-hidden="true">
          <span className="roll-strip" style={{ "--d": Number(now[i]), "--k": target.length - 1 - i } as React.CSSProperties}>
            {COLUMN.map((d) => <span key={d}>{d}</span>)}
          </span>
        </span>
      ))}
    </span>
  );
}

/** Biçimlenmiş sayı ("%42,5"): rakamlar kayar, işaretler yerinde durur. Metin okuyucuya bütün verilir. */
export function RollText({ text }: { text: string }) {
  const [shown, setShown] = useState(false);
  useEffect(() => {
    const id = setTimeout(() => setShown(true), 16);
    return () => clearTimeout(id);
  }, []);
  const chars = [...text];
  return (
    <span className="roll" aria-label={text} role="img">
      {chars.map((c, i) => (/\d/.test(c) ? (
        <span className="roll-col" key={chars.length - i} aria-hidden="true">
          <span className="roll-strip" style={{ "--d": shown ? Number(c) : 0, "--k": chars.length - 1 - i } as React.CSSProperties}>
            {COLUMN.map((d) => <span key={d}>{d}</span>)}
          </span>
        </span>
      ) : <span className="roll-sign" key={chars.length - i} aria-hidden="true">{c}</span>))}
    </span>
  );
}

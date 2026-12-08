// "Masa" sözcük işareti. YER TUTUCU: logo hazır olunca yalnız bu dosya değişir (açılış animasyonu burayı kullanır).
export function BrandMark({ animated = true }: { animated?: boolean }) {
  const letters = Array.from("Purrdesk");
  return (
    <span className="brand-mark" role="img" aria-label="Purrdesk" data-animated={animated}>
      {letters.map((ch, i) => (
        <span key={i} className="brand-letter" aria-hidden="true" style={{ ["--i" as string]: i }}>{ch}</span>
      ))}
    </span>
  );
}

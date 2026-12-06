// Paket D: hava için şehir seçimi. Türkiye il merkezleri ağsız da gelir (daemon yerel listesi); serbest arama Open-Meteo.
// Durumlar: boş giriş ipucu, aranıyor, sonuç, bulunamadı, ağ yok notu, bağlantı hatası, kaydediliyor, kayıt hatası.
import { useEffect, useState } from "react";
import { searchWeatherPlaces, setWeatherPlace } from "../../app/actions";
import { Dialog, Input } from "../../components/ui";
import type { WeatherPlace, WeatherSearchResult } from "../../lib/protocol.gen";
import { placeDetail, SEARCH_DEBOUNCE_MS } from "../../lib/weather";

type Outcome = { query: string; value: WeatherSearchResult | string };

/** Açıkken bağlanır (kapanınca durum kendiliğinden sıfırlanır): ebeveyn `{open && <CityPicker … />}` ile çizer. */
export function CityPicker({ current, onClose }: { current: string; onClose(): void }) {
  const [query, setQuery] = useState("");
  const [outcome, setOutcome] = useState<Outcome | null>(null);
  const [saving, setSaving] = useState<string | null>(null);
  const [saveError, setSaveError] = useState("");
  const q = query.trim();

  useEffect(() => {
    if (!q) return;
    let live = true; // daha yeni bir arama başladıysa eski yanıt ekranı ezmez
    const t = setTimeout(() => {
      void searchWeatherPlaces(q).then((value) => { if (live) setOutcome({ query: q, value }); });
    }, SEARCH_DEBOUNCE_MS);
    return () => { live = false; clearTimeout(t); };
  }, [q]);

  const phase = !q ? "idle" : outcome?.query !== q ? "searching" : typeof outcome.value === "string" ? "error" : "done";
  const result = outcome && typeof outcome.value !== "string" ? outcome.value : null;

  const pick = async (place: WeatherPlace) => {
    setSaving(place.name);
    setSaveError("");
    const err = await setWeatherPlace(place);
    setSaving(null);
    if (err) setSaveError(err);
    else onClose();
  };

  return (
    <Dialog open onClose={onClose} title="Hava için şehir" className="city-dialog">
      <div className="dialog-body city-body">
        <Input type="search" aria-label="Şehir ara" placeholder="Şehir ya da ilçe" value={query} maxLength={80}
          onChange={(e) => setQuery(e.target.value)} />
        <span className="meta faint">Şu an: {current || "ayarlanmadı"}</span>
        <div className="city-results" role="status" aria-live="polite">
          {phase === "idle" && <span className="meta faint">Türkiye illeri ağ olmadan da bulunur; ilçe ve yurt dışı için çevrim içi aranır</span>}
          {phase === "searching" && <span className="meta faint">Aranıyor</span>}
          {phase === "error" && <span className="meta error-text">Arama yapılamadı: {String(outcome?.value)}</span>}
          {phase === "done" && result && (
            <>
              {result.note && <span className="meta faint">{result.note}</span>}
              {result.places.length === 0 ? (
                <span className="meta">“{query.trim()}” bulunamadı. Yazımı kontrol et ya da yakındaki büyük bir şehri dene</span>
              ) : (
                <ul className="city-list" aria-label="Sonuçlar">
                  {result.places.map((p) => (
                    <li key={`${p.name}-${p.latitude}-${p.longitude}`}>
                      <button type="button" className="city-item" disabled={saving !== null} onClick={() => void pick(p)}>
                        <span className="city-name">{p.name}</span>
                        <span className="meta faint">{placeDetail(p)}</span>
                        {saving === p.name && <span className="meta">Kaydediliyor</span>}
                      </button>
                    </li>
                  ))}
                </ul>
              )}
            </>
          )}
        </div>
        {saveError && <span className="meta error-text" role="alert">Kaydedilemedi: {saveError}</span>}
      </div>
    </Dialog>
  );
}

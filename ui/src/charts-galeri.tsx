// F3-6 grafik galerisi: dört biçim ve uç nokta örnekleri. Yalnız önizleme ve görsel regresyon (e2e/f3-6.spec.ts) içindir.
// Adres parametreleri: ?tema=acik (tokens.css açık teması), ?hareket=azalt (hareketi azalt ayarı).
import "@fontsource-variable/geist/wght.css";
import "./design/base.css";
import "./design/components.css";
import "./design/layout.css";
import "./design/views.css";
import "./design/katman.css";
import "./components/charts/galeri.css";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { BarChart, HeatGrid, LineChart, TimelineChart } from "./components/charts";

const q = new URLSearchParams(location.search);
document.documentElement.dataset.theme = q.get("tema") === "acik" ? "light" : "dark";
document.documentElement.dataset.reduceMotion = String(q.get("hareket") === "azalt");

// Sabit tohumlu sahte veri: ekran görüntüleri her koşuda aynı.
const rng = (seed: number) => () => { seed = (seed * 1664525 + 1013904223) % 4294967296; return seed / 4294967296; };
const DAY = 86_400_000;
const T0 = new Date(2026, 9, 18, 12, 0).getTime(); // yerel öğlen; 25 Ekim 2026 kış saati geçişini aşar

const r1 = rng(7);
const monthly = Array.from({ length: 30 }, (_, i) => ({ x: T0 + i * DAY, y: 100 + Math.sin(i / 4) * 12 + i * 0.6 + r1() * 4 }));
const withGaps = monthly.map((p, i) => (i >= 11 && i <= 14 ? { ...p, y: i % 2 ? NaN : null } : i === 20 ? { ...p, y: Infinity } : p));
const negative = Array.from({ length: 24 }, (_, i) => ({ x: T0 + i * 3_600_000, y: Math.sin(i / 3) * 40 - 5 }));
const r2 = rng(99);
const huge = Array.from({ length: 5000 }, (_, i) => ({ x: T0 + i * 600_000, y: Math.sin(i / 90) * 30 + Math.sin(i / 7) * 4 + r2() * 3 + (i === 2500 ? 90 : 0) }));

const bars = [["Pzt", 5], ["Sal", 8], ["Çar", 3], ["Per", 12], ["Cum", 9], ["Cmt", 2], ["Paz", 6]].map(([label, value]) => ({ label: label as string, value: value as number }));
const barsNeg = [["Oca", 4], ["Şub", -3], ["Mar", 7], ["Nis", -6], ["May", 2], ["Haz", NaN], ["Tem", 9]].map(([label, value]) => ({ label: label as string, value: value as number }));
const barsLong = [
  { label: "Uluslararası Mesleki Yabancı Dil Ödevi", value: 14 },
  { label: "Şişli Çağlayan Güneşli Işıklı Öğrenci", value: 9 },
  { label: "مشروع الجامعة الكبير", value: 11 },
  { label: "Kısa", value: 4 },
  { label: "😀😀😀 emoji projesi", value: 6 },
];

const r3 = rng(3);
const heat = Array.from({ length: 150 }, (_, i) => {
  const d = new Date(2026, 5, 20 + i); // 20 Haziran'dan 17 Kasım'a, iki DST sınırı yok ama Ekim sonu var
  const wk = d.getDay() === 0 || d.getDay() === 6;
  const v = r3() < (wk ? 0.35 : 0.8) ? Math.round(r3() * 14 * (wk ? 0.4 : 1)) : 0;
  return { date: `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`, value: v };
});
// DST günleri açıkça: 25 Ekim 2026 (AB kış saati), 29 Mart 2026
const heatDst = [
  { date: "2026-10-24", value: 3 }, { date: "2026-10-25", value: 9 }, { date: "2026-10-26", value: 5 },
  { date: new Date(2026, 9, 25, 1, 30).getTime(), value: 4 }, { date: "bozuk", value: 5 }, { date: "2026-02-31", value: 2 },
];

const decisions = [
  { t: new Date(2026, 9, 28).getTime(), label: "SQLite WAL", detail: "Tek yazıcı, çok okuyucu" },
  { t: new Date(2026, 10, 2).getTime(), label: "Koyu mor palet", detail: "P25 tasarım yönü" },
  { t: new Date(2026, 10, 3).getTime(), label: "Toplayıcı ayrı süreç" },
  { t: new Date(2026, 10, 3, 14).getTime(), label: "Token kapsamı" },
  { t: new Date(2026, 10, 3, 18).getTime(), label: "Çok uzun bir karar başlığı: oturum geçmişi dizini nasıl saklanacak" },
  { t: new Date(2026, 10, 9).getTime(), label: "Hareket kütüphanesi yok" },
  { t: new Date(2026, 10, 14).getTime(), label: "Gizli oturum" },
  { t: new Date(2026, 10, 16).getTime(), label: "Grafikler kendi SVG'miz" },
];
const manyEvents = Array.from({ length: 800 }, (_, i) => ({ t: T0 + i * 3_600_000 * 5, label: `Karar ${i + 1}` }));

// Denetim örnekleri (F3-6 denetçi): bozuk prop, bozuk zaman damgası, kayan nokta gürültüsü, birleşik emoji, gizli kapsayıcı.
const fam = "👨‍👩‍👧‍👦";
const noisy = [{ x: T0, y: 0.3 }, { x: T0 + DAY, y: 0.1 + 0.2 }, { x: T0 + 2 * DAY, y: 0.3 }];
const heatBad = [{ date: 1e15, value: 3 }, { date: -1e14, value: 2 }, { date: "2026-11-10", value: 4 }];

function Card({ title, children }: { title: string; children: React.ReactNode }) {
  return <section className="galeri-card"><h3>{title}</h3>{children}</section>;
}

function Galeri() {
  return (
    <main className="galeri" id="galeri">
      <h1>Grafik bileşenleri (F3-6)</h1>

      <section aria-label="Çizgi grafik">
        <h2>Çizgi ve sparkline</h2>
        <div className="galeri-grid">
          <Card title="30 günlük, alan dolgulu"><LineChart label="Günlük değer" data={monthly} area /></Card>
          <Card title="Boşluklu (null, NaN, Infinity)"><LineChart label="Boşluklu seri" data={withGaps} /></Card>
          <Card title="Negatif değerler, saatlik"><LineChart label="Saatlik sapma" data={negative} includeZero /></Card>
          <Card title="5000 nokta (seyreltilir, tepe korunur)"><LineChart label="Uzun seri" data={huge} /></Card>
          <Card title="Tek nokta"><LineChart label="Tek nokta" data={[{ x: T0, y: 42 }]} /></Card>
          <Card title="Tüm değerler eşit"><LineChart label="Düz seri" data={monthly.map((p) => ({ x: p.x, y: 7 }))} /></Card>
          <Card title="Boş veri"><LineChart label="Boş seri" data={[]} /></Card>
          <Card title="Hepsi geçersiz"><LineChart label="Geçersiz seri" data={[{ x: 1, y: NaN }, { x: 2, y: null }, { x: 3, y: Infinity }]} /></Card>
          <Card title="Sparkline (piyasa kartı)">
            <div className="galeri-row"><span className="galeri-stat">34,12</span><LineChart variant="spark" label="USD/TRY 30 gün" data={monthly} /></div>
            <div className="galeri-row"><span className="galeri-stat">7</span><LineChart variant="spark" label="Düz" data={monthly.map((p) => ({ x: p.x, y: 7 }))} /></div>
            <div className="galeri-row"><span className="galeri-stat">42</span><LineChart variant="spark" label="Tek nokta" data={[{ x: 1, y: 42 }]} /></div>
            <div className="galeri-row"><span className="galeri-stat">–</span><LineChart variant="spark" label="Boş" data={[]} /></div>
          </Card>
        </div>
      </section>

      <section aria-label="Çubuk grafik">
        <h2>Çubuk</h2>
        <div className="galeri-grid">
          <Card title="Haftalık oturum sayısı"><BarChart label="Haftalık oturum" data={bars} /></Card>
          <Card title="Negatif ve geçersiz değer"><BarChart label="Aylık fark" data={barsNeg} /></Card>
          <Card title="Çok uzun etiketler, Arapça, emoji"><BarChart label="Proje çalışma süresi" data={barsLong} /></Card>
          <Card title="Boş / hepsi eşit"><BarChart label="Boş" data={[]} height={72} /><BarChart label="Eşit" data={bars.map((b) => ({ ...b, value: 5 }))} height={110} /></Card>
        </div>
      </section>

      <section aria-label="Isı ızgarası">
        <h2>Isı ızgarası (haftalık etkinlik)</h2>
        <div className="galeri-grid">
          <Card title="20 hafta"><HeatGrid label="Haftalık etkinlik" cells={heat} /></Card>
          <Card title="Saat dilimi sınırı (25 Ekim kış saati), bozuk tarihler"><HeatGrid label="Kış saati günü" cells={heatDst} weeks={3} /></Card>
          <Card title="Boş"><HeatGrid label="Boş ızgara" cells={[]} /></Card>
          <Card title="Tek gün"><HeatGrid label="Tek gün" cells={[{ date: "2026-11-17", value: 5 }]} weeks={8} /></Card>
        </div>
      </section>

      <section aria-label="Zaman şeridi">
        <h2>Zaman şeridi (kararlar)</h2>
        <div className="galeri-grid">
          <Card title="Kararlar"><TimelineChart label="Kararlar" events={decisions} /></Card>
          <Card title="Tek olay"><TimelineChart label="Tek karar" events={[decisions[0]]} /></Card>
          <Card title="800 olay (son 200 çizilir)"><TimelineChart label="Çok karar" events={manyEvents} /></Card>
          <Card title="Boş"><TimelineChart label="Boş şerit" events={[]} /></Card>
        </div>
      </section>

      <section aria-label="Denetim">
        <h2>Denetim uç noktaları</h2>
        <div className="galeri-grid">
          <Card title="Kayan nokta gürültüsü (0,1+0,2 ve 0,3)"><LineChart label="Gürültülü düz seri" data={noisy} /></Card>
          <Card title="NaN prop'lar"><BarChart label="NaN proplu çubuk" data={bars} height={NaN} maxBars={NaN} maxLabelChars={NaN} /></Card>
          <Card title="Bozuk zaman damgası, NaN hafta"><HeatGrid label="Bozuk damgalı ızgara" cells={heatBad} weeks={NaN} levels={NaN} /></Card>
          <Card title="Birleşik emoji, NaN şerit"><TimelineChart label="Emoji şeridi" events={decisions.map((d) => ({ ...d, label: `${fam}${fam} ${d.label}` }))} maxLanes={NaN} maxEvents={Infinity} maxLabelChars={3} /></Card>
          <Card title="Gizli kapsayıcı"><div id="gizli" hidden><LineChart label="Gizli seri" data={monthly} /></div></Card>
        </div>
      </section>
    </main>
  );
}

createRoot(document.getElementById("root")!).render(<StrictMode><Galeri /></StrictMode>);

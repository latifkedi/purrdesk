// Ayarlar > Kısayollar: tablo + değiştirme. Tuş beklenirken olay yakalama aşamasında durdurulur, kısayol çalışmaz.
import { useEffect, useRef, useState, useSyncExternalStore } from "react";
import { setSetting } from "../../app/actions";
import { Button, Kbd } from "../../components/ui";
import { t } from "../../lib/dil";
import { insideTauri } from "../../lib/daemon";
import { applyGlobalHotkey, GLOBAL_HOTKEY_KEY, globalHotkey, globalHotkeyFailure, GLOBAL_HOTKEYS, globalHotkeyText, onGlobalHotkeyFailure } from "../../lib/globalHotkey";
import { comboProblem, comboText, eventCombo, FIXED_SHORTCUTS, SHORTCUTS, SHORTCUTS_KEY, shortcuts } from "../../lib/shortcuts";
import { useStore } from "../../lib/store";

function readRaw(value: unknown): Record<string, string> {
  if (typeof value !== "object" || value === null || Array.isArray(value)) return {};
  return Object.fromEntries(Object.entries(value).filter((e): e is [string, string] => typeof e[1] === "string"));
}

/** Purrdesk arkadayken de çalışan tuş. Önce Windows'a kaydedilir; alınamazsa ayar değişmez. */
function GlobalHotkeyRow({ onError }: { onError(text: string): void }) {
  const value = useStore((s) => globalHotkey(s.settings[GLOBAL_HOTKEY_KEY]));
  const failure = useSyncExternalStore(onGlobalHotkeyFailure, globalHotkeyFailure);
  const [busy, setBusy] = useState(false);
  const choose = async (next: string) => {
    onError("");
    setBusy(true);
    try {
      await applyGlobalHotkey(next);
      await setSetting(GLOBAL_HOTKEY_KEY, next).catch(async (e: unknown) => {
        await applyGlobalHotkey(value).catch(() => undefined); // ekranda yazan tuş ile çalışan tuş ayrışmasın
        throw e;
      });
    } catch (e) {
      onError((e as Error).message || t("Ayar kaydedilemedi", "Could not save the setting"));
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="setting-row" data-testid="genel-kisayol">
      <div className="setting-copy">
        <span className="launch-name">{t("Purrdesk'i öne getir (her yerden)", "Bring Purrdesk to the front (from anywhere)")}</span>
        <span className="meta faint">{t("Başka bir programdayken de çalışır. Purrdesk öndeyse simge durumuna küçültür.", "Works while you are in another program. If Purrdesk is already in front, it minimizes.")}</span>
        {value && failure && (
          <span className="meta error-text" role="status">{t("Şu an çalışmıyor.", "Not working right now.")} {failure}{" "}
            <Button variant="ghost" disabled={busy} onClick={() => { setBusy(true); void applyGlobalHotkey(value).catch(() => undefined).finally(() => setBusy(false)); }}>{t("Yeniden dene", "Try again")}</Button>
          </span>
        )}
      </div>
      <select className="select" aria-label={t("Genel kısayol", "Global shortcut")} value={value} disabled={busy}
        onChange={(e) => void choose(e.target.value)}>
        <option value="">{t("Kapalı", "Off")}</option>
        {GLOBAL_HOTKEYS.map((c) => <option key={c} value={c}>{globalHotkeyText(c)}</option>)}
      </select>
    </div>
  );
}

export function ShortcutsSection() {
  const raw = useStore((s) => s.settings[SHORTCUTS_KEY]);
  const [waiting, setWaiting] = useState<string | null>(null);
  const [error, setError] = useState("");
  const list = shortcuts();
  const over = readRaw(raw);

  const save = (next: Record<string, string>) => {
    setError("");
    setSetting(SHORTCUTS_KEY, next).catch((e: Error) => setError(e.message || t("Ayar kaydedilemedi", "Could not save the setting")));
  };
  const assign = (id: string, combo: string | null) => {
    const next = { ...readRaw(useStore.getState().settings[SHORTCUTS_KEY]) };
    const own = SHORTCUTS.find((s) => s.id === id);
    // Varsayılan tuş bu arada başka bir işe verildiyse sessizce geri alınmaz: önce orası değişmeli.
    const taken = combo === null && own ? comboProblem(own.combo, id) ?? (own.also ? comboProblem(own.also, id) : null) : null;
    if (taken) { setError(taken); return; }
    // Varsayılana dönen satır ayarda tutulmaz: ileride varsayılan değişirse kullanıcı da yenisini alır.
    if (combo === null || combo === own?.combo) delete next[id];
    else next[id] = combo;
    save(next);
  };

  // Beklerken "Değiştir" düğmesi yerinden kalkar; bitince klavye odağı aynı satıra döner.
  const box = useRef<HTMLElement>(null);
  const last = useRef<string | null>(null);
  useEffect(() => {
    if (waiting) last.current = waiting;
    else if (last.current && (document.activeElement === null || document.activeElement === document.body)) {
      box.current?.querySelector<HTMLElement>(`[data-testid="kisayol-${last.current}"] button`)?.focus();
    }
  }, [waiting]);

  useEffect(() => {
    if (!waiting) return;
    const onKey = (e: KeyboardEvent) => {
      e.preventDefault();
      e.stopImmediatePropagation();
      if (e.repeat) return;
      const bare = !e.ctrlKey && !e.altKey && !e.metaKey && !e.shiftKey;
      if (bare && e.key === "Escape") { setWaiting(null); setError(""); return; }
      if (["Control", "Shift", "Alt", "Meta", "AltGraph"].includes(e.key)) return;
      const combo = eventCombo(e);
      const why = combo ? comboProblem(combo, waiting)
        : t("Ctrl ya da Ctrl+Shift ile birlikte bir tuşa bas.", "Press a key together with Ctrl or Ctrl+Shift.");
      if (why) { setError(why); return; }
      assign(waiting, combo);
      setWaiting(null);
    };
    const stop = () => setWaiting(null); // pencere odağı gidince bekleme kapanır
    window.addEventListener("keydown", onKey, true);
    window.addEventListener("blur", stop);
    return () => { window.removeEventListener("keydown", onKey, true); window.removeEventListener("blur", stop); };
  // eslint-disable-next-line react-hooks/exhaustive-deps -- assign her çizimde yenilenir ama ayarı depodan okur
  }, [waiting]);

  return (
    <section className="box" ref={box} aria-label={t("Kısayollar", "Shortcuts")}>
      <h2 className="section-label">{t("Kısayollar", "Shortcuts")}</h2>
      <p className="meta faint">{t("Dahili tarayıcı sayfası odaktayken varsayılan tuşlar geçerli kalır.", "While a page in the built-in browser has focus, the default keys still apply.")}</p>
      {error && <p className="meta error-text" role="alert">{error}</p>}
      {insideTauri() && <GlobalHotkeyRow onError={setError} />}
      {list.map((s) => {
        const fixed = FIXED_SHORTCUTS.has(s.id);
        const wait = waiting === s.id;
        return (
          <div className="setting-row" key={s.id} data-testid={`kisayol-${s.id}`}>
            <div className="setting-copy"><span className="launch-name">{s.label}</span></div>
            <div className="shortcut-edit">
              {wait ? <span className="meta" role="status">{t("Yeni tuşa bas · Esc vazgeçer", "Press the new keys · Esc cancels")}</span>
                : s.combo ? <><Kbd>{comboText(s.combo)}</Kbd>{s.also && <Kbd>{comboText(s.also)}</Kbd>}</>
                  : <span className="meta faint">{t("Kapalı", "Off")}</span>}
              {!fixed && !wait && (
                <>
                  <Button variant="ghost" aria-label={t(`${s.label}: kısayolu değiştir`, `${s.label}: change shortcut`)}
                    onClick={() => { setError(""); setWaiting(s.id); }}>{t("Değiştir", "Change")}</Button>
                  {s.combo && <Button variant="ghost" aria-label={t(`${s.label}: kısayolu kapat`, `${s.label}: turn shortcut off`)}
                    onClick={() => assign(s.id, "")}>{t("Kapat", "Turn off")}</Button>}
                  {s.id in over && <Button variant="ghost" aria-label={t(`${s.label}: varsayılana dön`, `${s.label}: back to default`)}
                    onClick={() => assign(s.id, null)}>{t("Varsayılan", "Default")}</Button>}
                </>
              )}
            </div>
          </div>
        );
      })}
      {Object.keys(over).length > 0 && (
        <Button variant="ghost" onClick={() => save({})}>{t("Tümünü varsayılana döndür", "Reset all to default")}</Button>
      )}
    </section>
  );
}

// Süren işin hatası, işi başlatan pencere ya da menü bu arada kapandıysa kaybolmaz: üst çubukta söylenir.
import { useCallback, useEffect, useRef, useState } from "react";
import { useStore } from "./store";

/** `useState("")` gibi; bileşen söküldüyse ya da `shown` kapalıysa metin üst çubuk bildirimine yazılır. */
export function useShownError(shown = true): readonly [string, (text: string) => void] {
  const [error, setError] = useState("");
  const visible = useRef(shown);
  useEffect(() => {
    visible.current = shown;
    return () => { visible.current = false; };
  }, [shown]);
  const report = useCallback((text: string) => {
    if (visible.current) setError(text);
    else if (text) useStore.getState().set({ notice: text });
  }, []);
  return [error, report];
}

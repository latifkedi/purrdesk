// W1-D: API bütçe uyarıları. Ana ekranda dikkat satırı (%80 ve %100) ve eşik aşılınca tek seferlik bildirim.
import { useEffect, useRef } from "react";
import { Dot } from "../../components/ui";
import { alertText, budgetAlerts, newAlerts } from "../../lib/apiAccounts";
import { useStore } from "../../lib/store";

export function BudgetStrip() {
  const accounts = useStore((s) => s.accounts);
  const go = useStore((s) => s.go);
  const alerts = budgetAlerts(accounts);
  if (alerts.length === 0) return null;
  return (
    <button type="button" className="comp-badge" data-testid="butce-satiri" onClick={() => go("panel", { panelId: "limit" })}
      aria-label={`API bütçe uyarısı: ${alerts.map(alertText).join("; ")}. Limit sayfasını aç`}>
      <Dot tone={alerts.some((a) => a.state === "over") ? "red" : "violet"} shape="square" />
      <span>{alerts.map(alertText).join(" · ")}</span>
    </button>
  );
}

/** Eşik yeni aşılınca üst çubukta bildirim (toast). Açılışta zaten aşılmış olanlar da bir kez bildirilir. */
export function ApiBudgetWatcher() {
  const accounts = useStore((s) => s.accounts);
  const loaded = useStore((s) => s.loaded);
  const seen = useRef(new Map<string, number>());
  useEffect(() => {
    if (!loaded) return;
    const fresh = newAlerts(accounts, seen.current);
    if (fresh.length > 0) useStore.getState().set({ notice: fresh.map(alertText).join(" · ") });
  }, [accounts, loaded]);
  return null;
}

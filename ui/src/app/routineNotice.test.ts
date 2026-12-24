// @vitest-environment jsdom
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import * as notify from "../lib/notify";
import type { RoutineFinished } from "../lib/protocol.gen";
import { useStore } from "../lib/store";
import { onRoutineFinished, routineNoticeText } from "./routineNotice";

const ev = (o: Partial<RoutineFinished> = {}): RoutineFinished => ({ routine_id: "r1", name: "Yedek", action: "command", trigger: "schedule", status: "error", failures: 1, disabled: false, ...o });
beforeEach(() => { useStore.setState({ notice: "", settings: {} }); vi.spyOn(notify, "sendDesktopNotice").mockImplementation(() => undefined); });
afterEach(() => vi.restoreAllMocks());

it("yalnız zamanında çalışanın ilk hatası ve kapanışı bildirilir", () => {
  expect(routineNoticeText(ev())).toBe("Rutin hata verdi: Yedek");
  expect(routineNoticeText(ev({ status: "timeout" }))).toBe("Rutin süresinde bitmedi: Yedek");
  expect(routineNoticeText(ev({ failures: 3, disabled: true }))).toContain("Rutin kapatıldı: Yedek");
  expect(routineNoticeText(ev({ status: "ok", failures: 0, action: "agent" }))).toContain("Rutin bitti: Yedek");
  for (const o of [{ failures: 2 }, { status: "ok" as const, action: "agent" as const, trigger: "manual" as const }, { trigger: "manual" as const }, { status: "ok" as const, failures: 0 }, { status: "cancelled" as const }]) expect(routineNoticeText(ev(o))).toBeNull();
});

it("pencere odaktayken yalnız içeride, değilken masaüstünde de gösterilir; ayar kapalıysa masaüstüne gitmez", () => {
  const focus = vi.spyOn(document, "hasFocus").mockReturnValue(true);
  onRoutineFinished(ev());
  expect(useStore.getState().notice).toBe("Rutin hata verdi: Yedek");
  expect(notify.sendDesktopNotice).not.toHaveBeenCalled();
  focus.mockReturnValue(false);
  onRoutineFinished(ev());
  expect(notify.sendDesktopNotice).toHaveBeenCalledTimes(1);
  useStore.setState({ settings: { notifications: false } });
  onRoutineFinished(ev());
  expect(notify.sendDesktopNotice).toHaveBeenCalledTimes(1);
});

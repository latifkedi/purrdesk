import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, describe, expect, it, vi } from "vitest";
import {
  UPDATER_AUTO_KEY,
  UPDATER_CHANNEL_KEY,
  checkForUpdates,
  installUpdate,
  isAutoUpdateEnabled,
  parseUpdaterChannel,
} from "./updater";
import { runAutoUpdateCheckIfEnabled } from "../app/actions/updaterActions";
import { useStore } from "./store";
import { AppLogsSection } from "../views/settings/AppLogsSection";
import { TR } from "../metin/tr";

describe("v03-public updater yardımcıları ve IPC", () => {
  afterEach(() => {
    vi.restoreAllMocks();
    delete (globalThis as { window?: unknown }).window;
    useStore.setState({ settings: {} });
  });

  it("kanal ve otomatik denetim tercihlerini güvenli varsayılanlarla çözer", () => {
    expect(parseUpdaterChannel("preview")).toBe("preview");
    expect(parseUpdaterChannel("stable")).toBe("stable");
    expect(parseUpdaterChannel("nightly")).toBe("stable");
    expect(parseUpdaterChannel(undefined)).toBe("stable");

    expect(isAutoUpdateEnabled({})).toBe(true);
    expect(isAutoUpdateEnabled({ [UPDATER_AUTO_KEY]: true })).toBe(true);
    expect(isAutoUpdateEnabled({ [UPDATER_AUTO_KEY]: false })).toBe(false);
  });

  it("Tauri dışında ağ/IPC çağrısı yapmadan güvenli sonuç döner", async () => {
    const res = await checkForUpdates("stable");
    expect(res.configured).toBe(false);
    expect(res.available).toBe(false);
    expect(res.reason).toBe("tauri_disinda");

    const inst = await installUpdate("stable");
    expect(inst).toEqual({ installed: false, version: null, daemon_stopped: false });
  });

  it("Tauri içinde updater_check ve updater_install komutlarını kanal bilgisiyle çağırır", async () => {
    const invoke = vi.fn()
      .mockResolvedValueOnce({
        configured: true,
        available: true,
        current_version: "0.2.3",
        version: "0.3.0",
        date: "2026-12-02",
        body: "Yeni sürüm",
        channel: "preview",
        reason: null,
      })
      .mockResolvedValueOnce({
        installed: true,
        version: "0.3.0",
        daemon_stopped: true,
      });
    (globalThis as { window?: unknown }).window = { __TAURI_INTERNALS__: { invoke } };

    const check = await checkForUpdates("preview");
    expect(invoke).toHaveBeenNthCalledWith(1, "updater_check", { channel: "preview" });
    expect(check.available).toBe(true);
    expect(check.version).toBe("0.3.0");

    const inst = await installUpdate("preview");
    expect(invoke).toHaveBeenNthCalledWith(2, "updater_install", { channel: "preview" });
    expect(inst).toEqual({ installed: true, version: "0.3.0", daemon_stopped: true });
  });

  it("runAutoUpdateCheckIfEnabled kapalıyken null döner, açıkken kayıtlı kanalla denetler", async () => {
    const invoke = vi.fn().mockResolvedValue({
      configured: true,
      available: false,
      current_version: "0.2.3",
      version: null,
      date: null,
      body: null,
      channel: "preview",
      reason: null,
    });
    (globalThis as { window?: unknown }).window = { __TAURI_INTERNALS__: { invoke } };

    useStore.setState({ settings: { [UPDATER_AUTO_KEY]: false, [UPDATER_CHANNEL_KEY]: "preview" } });
    expect(await runAutoUpdateCheckIfEnabled()).toBeNull();
    expect(invoke).not.toHaveBeenCalled();

    useStore.setState({ settings: { [UPDATER_AUTO_KEY]: true, [UPDATER_CHANNEL_KEY]: "preview" } });
    const res = await runAutoUpdateCheckIfEnabled();
    expect(res?.configured).toBe(true);
    expect(invoke).toHaveBeenCalledWith("updater_check", { channel: "preview" });
  });

  it("AppLogsSection güncelleme denetim düğmesi ve otomatik/kanal ayarlarını gösterir", () => {
    useStore.setState({ settings: { [UPDATER_AUTO_KEY]: true, [UPDATER_CHANNEL_KEY]: "stable" } });
    const html = renderToStaticMarkup(createElement(AppLogsSection));
    expect(html).toContain(TR.guncelleme.baslik);
    expect(html).toContain(TR.guncelleme.denetle);
    expect(html).toContain(TR.guncelleme.otomatikBaslik);
    expect(html).toContain(TR.guncelleme.kanalBaslik);
  });
});

import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { openAgentTarget } from "../app/actions/terminalActions";
import { LAYOUT_KEY, keepLiveLayout, parseLayout } from "../terminal/layout";
import type { Snapshot, Terminal } from "./protocol.gen";
import { useStore } from "./store";
import type { BrowserPageState } from "./store";

const ilk = useStore.getState();
const tab = (panes: string[], focus = panes[0]) => ({ id: "tab-a", name: "", dir: "cols", panes, focus });
const terminaller = [{ id: "a" }, { id: "b" }] as Terminal[];
const snap = (layout: unknown): Snapshot =>
  ({ projects: [], terminals: terminaller, agents: [], tasks: [], attention: [], settings: { [LAYOUT_KEY]: layout } }) as unknown as Snapshot;
const duzen = () => parseLayout(useStore.getState().settings[LAYOUT_KEY]).tabs;

beforeEach(() => {
  useStore.setState({
    ...ilk, loaded: true, terminals: terminaller, terminalId: "a",
    browserPages: [{ id: "gizli", incognito: true }] as BrowserPageState[],
    settings: { [LAYOUT_KEY]: { tabs: [tab(["a", "page:gizli"], "page:gizli")] } },
  });
});
afterEach(() => useStore.setState(ilk, true));

it("yeniden bağlanınca kaydedilmeyen sayfayı da gösteren sekme bölünmez", () => {
  useStore.getState().setSnapshot(snap({ tabs: [tab(["a"])] }));
  expect(duzen()).toEqual([tab(["a", "page:gizli"], "page:gizli")]);
});

it("kayıtlı düzen başka yerde değiştiyse o geçerlidir", () => {
  useStore.getState().setSnapshot(snap({ tabs: [tab(["a", "b"])] }));
  expect(duzen()).toEqual([tab(["a", "b"])]);
});

it("kaydedilmeyen sayfa yoksa ekrandaki düzen saklanmaz", () => {
  const layout = { tabs: [tab(["a"], "a")] };
  expect(keepLiveLayout(layout, layout, new Set())).toBe(false);
});

it("kapanmış terminalin eski bildirimi başka terminali değil projeyi açar", () => {
  const go = vi.fn();
  useStore.setState({ go, projects: [{ id: "p" }] as never });
  openAgentTarget({ terminal_id: "kapandi", project_id: "p" });
  expect(go.mock.calls).toEqual([["project", { projectId: "p" }]]);
  openAgentTarget({ terminal_id: "b", project_id: "p" });
  expect(go).toHaveBeenLastCalledWith("terminals", { terminalId: "b", projectId: "p" });
});

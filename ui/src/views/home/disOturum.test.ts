// @vitest-environment jsdom
// Purrdesk dışında açılmış oturum beklerken: olmayan terminale "git" düğmesi çizilmez, projesi varsa projeye gider.
import { act, createElement } from "react";
import { createRoot } from "react-dom/client";
import { expect, it, vi } from "vitest";
import { useStore } from "../../lib/store";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

vi.mock("../../app/connection", () => ({ client: { request: vi.fn(() => new Promise(() => undefined)) } }));

const { HomeHero } = await import("./HomeHero");
const { HomeStrips } = await import("./HomeStrips");

async function draw(target: { terminal_id: string | null; project_id: string | null }) {
  useStore.setState({
    view: "home", projectId: null, terminalId: null,
    projects: [{ id: "p1", name: "Masa", workers: [] }],
    attention: [{ session_id: "s1", state: "your_turn", since: Date.now(), ...target }],
  });
  const el = document.body.appendChild(document.createElement("div"));
  const root = createRoot(el);
  await act(async () => root.render(createElement("div", null, createElement(HomeHero, { activity: [] }), createElement(HomeStrips, {}))));
  const buttons = [...el.querySelectorAll<HTMLButtonElement>(".focus-actions .btn, .attn-go")];
  return { el, buttons, done: async () => { await act(async () => root.unmount()); el.remove(); } };
}

it("projesi bilinen dış oturumun düğmeleri projeye gider", async () => {
  const { buttons, done } = await draw({ terminal_id: null, project_id: "p1" });
  expect(buttons.map((b) => b.textContent)).toEqual(["Projeye git", "Projeye git"]);
  await act(async () => buttons[0].click());
  expect(useStore.getState()).toMatchObject({ view: "project", projectId: "p1" });
  await done();
});

it("gidecek yeri olmayan dış oturumda ölü düğme yok, ne yapılacağı yazar", async () => {
  const { el, buttons, done } = await draw({ terminal_id: null, project_id: null });
  expect(buttons).toHaveLength(0);
  expect(el.querySelector(".focus-actions")?.textContent).toContain("Açtığın pencereden yanıtla");
  await done();
});

it("terminali olan oturum terminale gider", async () => {
  const { buttons, done } = await draw({ terminal_id: "t1", project_id: "p1" });
  expect(buttons.map((b) => b.textContent)).toEqual(["Terminale git", "Terminale git"]);
  await done();
});

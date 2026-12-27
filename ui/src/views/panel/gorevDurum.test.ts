// @vitest-environment jsdom
// Görev panosu: seçilen durum yazılınca kutuda başka bir durum seçiliymiş gibi durmaz; düğme görüneni yazar.
import { act, createElement } from "react";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { useStore } from "../../lib/store";

vi.mock("../../app/connection", () => ({ client: { request: vi.fn(() => new Promise(() => undefined)) } }));
const { PanelPage } = await import("./PanelPage");
afterEach(cleanup);

it("durum yazıldıktan sonra kutu boş seçime döner ve düğme kapanır", async () => {
  const task = (status: string) => [{ id: "g1", project: "A", title: "İş", status, started: null, details: [], editable: true }] as never;
  useStore.setState({ view: "panel", panelId: "tasks", tasks: task("bekliyor") });
  render(createElement(PanelPage));
  const box = () => screen.getByLabelText("Durum: İş") as HTMLSelectElement;
  const button = () => screen.getByRole("button", { name: "Durumu değiştir" }) as HTMLButtonElement;
  fireEvent.change(box(), { target: { value: "test bekliyor" } });
  expect(button().disabled).toBe(false);
  await act(async () => useStore.setState({ tasks: task("test bekliyor") })); // yazıldı, pano yeniden okundu
  expect(box().selectedOptions[0]?.textContent).toBe("Durum…");
  expect(button().disabled).toBe(true);
  await act(async () => useStore.setState({ tasks: task("hata") })); // durum sonra değişince eski seçim kendiliğinden geri gelmez
  expect(button().disabled).toBe(true);
});

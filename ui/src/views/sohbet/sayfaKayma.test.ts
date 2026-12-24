// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { createElement } from "react";
import { afterEach, expect, it, vi } from "vitest";

const request = vi.hoisted(() => vi.fn());
vi.mock("../../app/connection", () => ({ client: { request, on: () => () => undefined } }));

import { useStore } from "../../lib/store";
import { sohbetCopy } from "../../lib/sohbet";
import { Sohbet } from "./Sohbet";

afterEach(cleanup);

const row = (n: number) => ({ id: `claude:${n}`, provider: "claude", title: `Sohbet ${n}`, message_count: 1 });

it("araya yeni sohbet girip sayfa kayınca aynı sohbet iki kez listelenmez", async () => {
  useStore.setState({ loaded: true, conn: "open" } as never);
  request.mockImplementation((cmd: string, d: { offset?: number }) => {
    if (cmd !== "sohbet.list") return Promise.resolve({ sources: [], sessions: 0, messages: 0 });
    return Promise.resolve(d.offset ? { sessions: [row(2), row(3)], more: false } : { sessions: [row(1), row(2)], more: true });
  });
  render(createElement(Sohbet));
  fireEvent.click(await screen.findByText(sohbetCopy("tr").dahaFazla));
  await waitFor(() => expect(screen.getByText("Sohbet 3")).toBeTruthy());
  expect(screen.getAllByText("Sohbet 2")).toHaveLength(1);
});

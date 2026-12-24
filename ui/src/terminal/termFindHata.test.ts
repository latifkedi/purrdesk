// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { createElement } from "react";
import { afterEach, expect, it, vi } from "vitest";

const request = vi.hoisted(() => vi.fn());
vi.mock("../app/connection", () => ({ client: { request } }));
vi.mock("./find", () => ({ gotoMatch: vi.fn(), searchBuffer: () => [] }));

import { TR } from "../metin/tr";
import { TermFind } from "./TermFind";
import type { PooledTerm } from "./termPool";

afterEach(cleanup);

it("kayıt araması hata verince eşleşme yok demez; yeniden denenince sonuç gelir", async () => {
  request.mockRejectedValueOnce(new Error("kopuk")).mockResolvedValueOnce({ hits: [] });
  const inst = { term: { clearSelection: vi.fn() } } as unknown as PooledTerm;
  render(createElement(TermFind, { inst, terminalId: "t1", projectId: null, profile: "claude", hidden: false, onClose: vi.fn() }));
  fireEvent.change(screen.getByRole("textbox"), { target: { value: "hata" } });
  fireEvent.click(screen.getByText(TR.kayit.kayittaAra));
  expect((await screen.findByRole("alert")).textContent).toBe(TR.kayit.kayitHata);
  expect(screen.queryByText(TR.kayit.kayitSonucYok)).toBeNull();
  fireEvent.click(screen.getByText(TR.kayit.kayittaAra));
  expect(await screen.findByText(TR.kayit.kayitSonucYok)).toBeTruthy();
  expect(screen.queryByRole("alert")).toBeNull();
});

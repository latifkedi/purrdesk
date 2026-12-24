// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { createElement } from "react";
import { act } from "react";
import { afterEach, expect, it, vi } from "vitest";

const request = vi.hoisted(() => vi.fn(() => Promise.resolve({})));
vi.mock("../app/connection", () => ({ client: { request } }));

import { useStore } from "../lib/store";
import { NoteDialog } from "./NoteDialog";

afterEach(cleanup);
const ac = (noteOpen: boolean) => act(() => useStore.setState({ noteOpen }));
const kutu = () => screen.getByLabelText<HTMLInputElement>("Not metni");

it("yarım not Esc ile kapanınca kaybolmaz; kaydedince ve Vazgeç deyince temizlenir", async () => {
  render(createElement(NoteDialog));
  ac(true);
  fireEvent.change(kutu(), { target: { value: "yarım fikir" } });
  ac(false);
  ac(true);
  expect(kutu().value).toBe("yarım fikir");
  fireEvent.click(screen.getByText("Kaydet"));
  await waitFor(() => expect(useStore.getState().noteOpen).toBe(false));
  expect(request).toHaveBeenCalledWith("inbox.append", { text: "yarım fikir" });
  ac(true);
  expect(kutu().value).toBe("");
  fireEvent.change(kutu(), { target: { value: "vazgeçilen" } });
  fireEvent.click(screen.getByText("Vazgeç"));
  ac(true);
  expect(kutu().value).toBe("");
});

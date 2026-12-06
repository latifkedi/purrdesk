// W1 ortak denetim: eski/sahte daemon `idea.list`'e `ideas` alanı olmadan yanıt verirse Fikirler özeti Paneller sayfasını düşürmesin.
import { beforeEach, describe, expect, it, vi } from "vitest";

const replies: unknown[] = [];

vi.mock("../app/connection", () => ({
  client: { request: vi.fn(() => Promise.resolve(replies.shift())) },
}));

import { useIdeas } from "./ideas";

describe("useIdeas.load beklenmeyen yanıt", () => {
  beforeEach(() => {
    useIdeas.setState({ ideas: [], loaded: false, error: "" });
  });

  it.each([[{}], [null], [{ ideas: "x" }], [undefined]])("yanıt %j: liste dizi kalır, hata görünür", async (reply) => {
    replies.push(reply);
    await useIdeas.getState().load();
    const s = useIdeas.getState();
    expect(Array.isArray(s.ideas)).toBe(true);
    expect(s.loaded).toBe(true);
    expect(s.error).not.toBe("");
  });

  it("geçerli yanıtta liste dolar, önceki hata silinir", async () => {
    useIdeas.setState({ error: "eski" });
    const idea = { id: 1, title: "t", note: "", status: "demleniyor", source: "masa", created_at: 1, updated_at: 1 };
    replies.push({ ideas: [idea] });
    await useIdeas.getState().load();
    expect(useIdeas.getState().ideas).toHaveLength(1);
    expect(useIdeas.getState().error).toBe("");
  });
});

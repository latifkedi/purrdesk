import { expect, it } from "vitest";
import { tintCode } from "./codeTint";

const only = (lang: string, code: string, kind: string) => tintCode(lang, code).filter((x) => x.kind === kind).map((x) => x.value);

it("yorum, metin ve anahtar sözcüğü ayırır; birleşim girdinin aynısıdır", () => {
  const ts = "const a = 'x // y'; // not\n/* çok\nsatır */ return `t${a}`; obj.default";
  expect(tintCode("ts", ts).map((x) => x.value).join("")).toBe(ts);
  expect(only("ts", ts, "c")).toEqual(["// not", "/* çok\nsatır */"]);
  expect(only("ts", ts, "s")).toEqual(["'x // y'", "`t${a}`"]);
  expect(only("ts", ts, "k")).toEqual(["const", "return"]); // .default alan adıdır
  expect(only("python", "def f(x):  # açıklama\n    return \"#a\"", "c")).toEqual(["# açıklama"]);
  expect(only("sql", "SELECT id FROM t -- hepsi", "k")).toEqual(["SELECT", "FROM"]);
  expect(only("bash", "echo $# a#b # son", "c")).toEqual(["# son"]);
});

it("tanınmayan dil ve çok uzun kod olduğu gibi kalır; kapanmamış metin takılmaz", () => {
  expect(tintCode("mermaid", "graph TD")).toEqual([{ kind: "", value: "graph TD" }]);
  const big = "const a = 1;\n".repeat(6000);
  expect(tintCode("ts", big)).toHaveLength(1);
  const open = `const s = "${"\\a".repeat(20_000)}`;
  const t0 = Date.now();
  expect(tintCode("ts", open).map((x) => x.value).join("")).toBe(open);
  expect(Date.now() - t0).toBeLessThan(1500);
});

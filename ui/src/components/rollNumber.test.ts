// v3 sayaç: basamaklara ayırma güvenli (negatif, ondalık, NaN sıfıra/tamsayıya iner).
import { describe, expect, it } from "vitest";
import { rollDigits } from "./RollNumber";

describe("RollNumber basamakları", () => {
  it("tamsayıyı basamaklara böler", () => {
    expect(rollDigits(0)).toEqual(["0"]);
    expect(rollDigits(42)).toEqual(["4", "2"]);
    expect(rollDigits(1207)).toEqual(["1", "2", "0", "7"]);
  });
  it("negatif, ondalık ve sayı olmayan değer güvenli", () => {
    expect(rollDigits(-3)).toEqual(["0"]);
    expect(rollDigits(7.9)).toEqual(["7"]);
    expect(rollDigits(Number.NaN)).toEqual(["0"]);
  });
});

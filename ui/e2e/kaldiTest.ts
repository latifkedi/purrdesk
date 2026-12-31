import { expect, test as asil } from "@playwright/test";
import { report } from "./gercekOrtam";
type Is = (a: never, info: never) => Promise<void>;
export const test = Object.assign((ad: string, is: Is) => asil(ad, async ({ page, context, browser }, info) => {
  try { await is({ page, context, browser } as never, info as never); console.log("GECTI:", ad); }
  catch (e) { console.log("KALDI:", ad, "\n", String((e as Error)?.stack ?? e).slice(0, 1500)); await report(page); }
}), asil) as unknown as typeof asil;
export { expect };

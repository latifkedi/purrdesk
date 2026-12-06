// Paket E: Dialog FOCUSABLE seçicisi gerçek tarayıcıda (vitest ortamı DOM'suz): hidden/disabled hariç, summary ve contenteditable dahil.
import { readFileSync } from "node:fs";
import { expect, test } from "@playwright/test";

const src = readFileSync("src/components/ui.tsx", "utf8");
const FOCUSABLE = /export const FOCUSABLE =([\s\S]*?);\r?\n/.exec(src)![1]
  .split(/"\s*\+\s*"/).map((p) => p.replace(/^[\s"]+|[\s"]+$/g, "")).join("");

test("FOCUSABLE seçicisi odaklanabilir öğeleri doğru ayırır", async ({ page }) => {
  await page.setContent(`<div id="c">
    <button id="b1">a</button><button id="b2" disabled>b</button>
    <input id="i1"><input id="i2" type="hidden"><input id="i3" disabled>
    <select id="s1"></select><textarea id="t1"></textarea>
    <details><summary id="sum">özet</summary>x</details>
    <div id="ce1" contenteditable>y</div><div id="ce2" contenteditable="true">y</div><div id="ce3" contenteditable="false">y</div>
    <a id="a1" href="#x">l</a><div id="tab0" tabindex="0">z</div><div id="tabm" tabindex="-1">z</div>
  </div>`);
  const ids = await page.evaluate((sel) => Array.from(document.querySelectorAll(sel)).map((e) => e.id), FOCUSABLE);
  expect(ids).toEqual(["b1", "i1", "s1", "t1", "sum", "ce1", "ce2", "a1", "tab0"]);
});

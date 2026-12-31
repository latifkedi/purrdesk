import { expect, type Page } from "@playwright/test";

/** Ana ekrandaki "Ajan başlat" düğmesini açar, pencereyi döndürür. */
export async function baslatPenceresi(page: Page) {
  await page.getByRole("region", { name: "Özet" }).getByRole("button", { name: "Ajan başlat" }).click();
  const box = page.getByRole("dialog", { name: "Ajan başlat" });
  await expect(box).toBeVisible();
  return box;
}

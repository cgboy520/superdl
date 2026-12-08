/** 竞价实例的须知确认、可回收标记与转按量冒烟。 */
import { expect, test } from "@playwright/test";

import {
  fillCustomImageForm,
  openCreateForSharedSku,
  pickBillingMode,
  setupUser,
  waitFirstRowRunning,
} from "./helpers";

test("买竞价并转按量", async ({ page }) => {
  await setupUser(page, "500");

  await openCreateForSharedSku(page);
  await pickBillingMode(page, /^竞\s*价/);
  await expect(page.getByText(/可能被回收/).first()).toBeVisible();

  await fillCustomImageForm(page);
  await page.getByRole("button", { name: "立即创建" }).click();

  const notice = page.getByRole("dialog", { name: "竞价实例须知" });
  await expect(notice).toBeVisible({ timeout: 15_000 });
  await notice.getByRole("button", { name: "知道了,创建" }).click();
  await expect(page).toHaveURL(/\/instances\/[0-9a-f]{32}/, { timeout: 20_000 });

  await page.goto("/instances");
  const row = await waitFirstRowRunning(page);
  await expect(row.getByText(/竞价/).first()).toBeVisible();
  await expect(row.getByText("可回收")).toBeVisible();

  await row.getByRole("button", { name: /更\s*多/ }).click();
  await page.getByRole("menuitem", { name: /转按量/ }).click();
  await page
    .getByRole("button", { name: /^确\s*定$|^确认转按量$/ })
    .last()
    .click();
  await expect(page.locator("[data-row-key]").first().getByText("可回收")).toBeHidden({
    timeout: 20_000,
  });
});

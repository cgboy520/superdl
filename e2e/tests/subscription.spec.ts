/** 包周期冒烟:创建页选包月 →「支付并创建」→ 余额一次性扣掉整段周期 → 列表显示「包月 · 剩 N 天」→ 续费 → 扣款回执 → 订单里有新购与续费两张 → 添加抬头后为已消费金额申请发票。 */
import { expect, test } from "@playwright/test";

import {
  fillCustomImageForm,
  moneyPattern,
  openCreateForSharedSku,
  pickBillingMode,
  setupUser,
  waitFirstRowRunning,
} from "./helpers";

test("买包月并续费", async ({ page }) => {
  await setupUser(page, "5000");

  await openCreateForSharedSku(page);
  await pickBillingMode(page, /^包\s*月/);

  await fillCustomImageForm(page);
  const submit = page.getByRole("button", { name: "支付并创建" });
  await expect(submit).toBeVisible({ timeout: 15_000 });
  await submit.click();

  await page.goto("/instances");
  const row = await waitFirstRowRunning(page);
  await expect(row.getByText(/包月/)).toBeVisible();
  await expect(row.getByText(/剩 \d+ 天/)).toBeVisible();

  await page.goto("/billing");
  const balance = await page
    .getByText(await moneyPattern(page))
    .first()
    .innerText();
  expect(Number(balance.replace(/[^\d.]/g, ""))).toBeLessThan(5000);

  await page.goto("/instances");
  await page
    .locator("[data-row-key]")
    .first()
    .getByRole("button", { name: /更\s*多/ })
    .click();
  await page.getByRole("menuitem", { name: /^续\s*费$/ }).click();
  await expect(page.getByText("应付")).toBeVisible({ timeout: 15_000 });
  await page.getByRole("button", { name: /^确认续费$/ }).click();
  await expect(page.getByText(/续费成功,本次扣款/)).toBeVisible({ timeout: 20_000 });

  await page.goto("/billing?tab=orders");
  await expect(page.getByText("包周期续费")).toBeVisible({ timeout: 15_000 });
  await expect(page.getByText("包周期新购")).toBeVisible();

  await page.goto("/billing?tab=invoices");
  await page.getByRole("button", { name: "发票抬头" }).first().click();
  await page.getByRole("button", { name: "添加抬头" }).click();
  await page.getByLabel("企业全称").fill("示例科技有限公司");
  await page.getByLabel("税号").fill("91310000MA1K0000X0");
  await page.getByRole("button", { name: /^保\s*存$/ }).click();
  await expect(page.getByText("抬头已保存")).toBeVisible();
  await page.keyboard.press("Escape");
  await page.getByRole("button", { name: "申请开票" }).click();
  await page.getByLabel("接收邮箱").fill("ap@example.com");
  await page.getByRole("button", { name: "提交申请" }).click();
  await expect(page.getByText("开票申请已提交")).toBeVisible({ timeout: 15_000 });
  await expect(page.getByRole("cell", { name: "待开票" }).first()).toBeVisible();
});

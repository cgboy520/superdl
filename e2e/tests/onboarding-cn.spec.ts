/** 国内配置(手机号注册、充值前实名)的新用户路径:引导指向实名,二维码刷新后仍在,认证后回到填好的创建页。
 *  只在 `primary_handle=phone` 且要求实名的部署上运行;刷脸由外部服务完成,这里只替换「已认证」的查询结果。 */
import { expect, test } from "@playwright/test";

const ID_NUMBER = "110101199001011237";
const MASKED = "110***********1237";

test("新用户实名后回到填好的创建页", async ({ page }) => {
  const site = (await (await page.request.get("/api/v1/site-config")).json()) as { primary_handle: string };
  const policies = (await (await page.request.get("/api/v1/policies")).json()) as {
    real_name_required_for_recharge: boolean;
    real_name_enabled: boolean;
  };
  test.skip(
    site.primary_handle !== "phone" || !policies.real_name_required_for_recharge || !policies.real_name_enabled,
    "needs the cn compliance profile with identity verification required",
  );
  test.setTimeout(60_000);
  page.setDefaultTimeout(15_000);

  const phone = `139${String(Date.now()).slice(-8)}`;
  await page.goto("/login?mode=register");
  await page.getByLabel("手机号", { exact: true }).fill(phone);
  const codeSent = page.waitForResponse((r) => r.url().includes("/api/v1/auth/verification-code"));
  await page.getByRole("button", { name: "获取验证码" }).click();
  expect((await codeSent).status()).toBe(204);
  await page.getByLabel("验证码").fill("123456");
  await page.getByRole("checkbox").check();
  await page.getByRole("button", { name: /^注\s*册$/ }).click();

  await expect(page).toHaveURL(/instances/);
  await expect(page.getByRole("button", { name: "用户菜单" })).toContainText(`139****${phone.slice(-4)}`);
  await expect(page.getByRole("main").getByRole("link", { name: "去认证" })).toHaveAttribute(
    "href",
    /^\/settings\?tab=realname&next=%2Fbilling/,
  );

  await page.goto("/billing");
  await expect(page.getByText("需先完成实名认证")).toBeVisible();

  await page.goto("/market");
  await page
    .locator("[data-row-key]", { hasText: "经济型" })
    .first()
    .getByRole("link", { name: /租\s*用/ })
    .click();
  await page.getByRole("button", { name: "更多设置" }).click();
  await page.getByLabel("实例名称").fill("first-box");
  await page.getByRole("button", { name: "未实名,去认证" }).click();

  await expect(page).toHaveURL(/settings\?tab=realname/);
  await page.getByLabel("姓名").fill("张三丰");
  await page.getByLabel("身份证号").fill(ID_NUMBER);
  await page.getByRole("button", { name: "生成认证二维码" }).click();
  await expect(page.getByText(/^剩余 \d+:\d\d$/)).toBeVisible();
  await page.reload();
  await expect(page.getByText(/^剩余 \d+:\d\d$/)).toBeVisible();

  await page.route("**/api/v1/me", async (route) => {
    const answer = await route.fetch();
    const me = (await answer.json()) as Record<string, unknown>;
    await route.fulfill({ response: answer, json: { ...me, kyc_status: "verified" } });
  });
  await page.route("**/api/v1/me/kyc", (route) =>
    route.fulfill({
      json: {
        state: "verified",
        expires_at: null,
        full_name: "张三丰",
        identity_masked: MASKED,
        verified_at: new Date().toISOString(),
      },
    }),
  );
  await expect(page.getByText(MASKED)).toBeVisible();
  await page.getByRole("button", { name: "继续创建" }).click();

  await expect(page).toHaveURL(/market\/create\/\d+\?.*draft=true/);
  await expect(page.getByRole("button", { name: "余额不足,去充值" })).toBeVisible();
  await expect(page.getByLabel("实例名称")).toHaveValue("first-box");
});

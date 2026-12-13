/** Admin console smoke: the first sign-in binds MFA, every page opens under its menu label, and the operator's
 *  main paths answer in business terms. Gated by SUPERDL_ADMIN_E2E. */
import { expect, test, type Page } from "@playwright/test";

import { fillTotp } from "./totp";

test.skip(
  !process.env.SUPERDL_ADMIN_E2E,
  "admin e2e is gated: SUPERDL_ADMIN_E2E=1 (needs a migrated, seeded API on 8000)",
);
test.describe.configure({ mode: "serial" });

const ADMIN = process.env.SUPERDL_ADMIN_BASE ?? "http://localhost:5174";
const SEED_ADMIN = {
  username: process.env.SUPERDL_ADMIN_USER ?? "admin",
  password: process.env.SUPERDL_ADMIN_PASSWORD ?? "admin123-dev",
};
/** Menu label → path, in menu order. */
const PAGES: [string, string][] = [
  ["总览", "/"],
  ["节点", "/nodes"],
  ["规格与定价", "/skus"],
  ["镜像", "/images"],
  ["用户", "/users"],
  ["实例", "/instances"],
  ["私网", "/netgw"],
  ["公网 IP", "/public-ips"],
  ["财务", "/finance"],
  ["工单", "/tickets"],
  ["平台状态", "/status"],
  ["监控", "/monitoring"],
  ["告警", "/alerts"],
  ["日志", "/logs"],
  ["设置", "/settings"],
];
/** Mechanism names an operator never has to read outside the diagnostics. */
const MECHANISM = /kata|hami|\bmig\b|RuntimeClass|节点池/i;

/** Sign in; the first sign-in forces the TOTP binding: read the manual key, enter the current code, keep the recovery codes. */
async function loginAndBindMfa(page: Page, username: string, password: string): Promise<void> {
  await page.goto(`${ADMIN}/login`);
  await page.getByLabel("用户名").fill(username);
  await page.getByLabel("密码").fill(password);
  await page.getByRole("button", { name: /^登\s*录$/ }).click();
  const secretEl = page.getByTestId("mfa-secret");
  await expect(secretEl).toBeVisible({ timeout: 15_000 });
  const secret = (await secretEl.innerText()).trim();
  expect(secret.length).toBeGreaterThanOrEqual(16);
  await fillTotp(page.getByPlaceholder("6 位动态码"), secret);
  await page.getByRole("button", { name: "完成绑定并登录" }).click();
  await page.getByRole("checkbox", { name: "我已离线保存恢复码" }).check();
  await page.getByRole("button", { name: "进入控制台" }).click();
  await expect(page).not.toHaveURL(/login/, { timeout: 15_000 });
}

let page: Page;

test.beforeAll(async ({ browser }) => {
  const context = await browser.newContext({ locale: "zh-CN", viewport: { width: 1440, height: 900 } });
  page = await context.newPage();
  page.setDefaultTimeout(20_000);
  await loginAndBindMfa(page, SEED_ADMIN.username, SEED_ADMIN.password);
});

test.afterAll(async () => {
  await page.context().close();
});

test("every page opens from the menu under its menu label", async () => {
  const nav = page.getByRole("navigation", { name: "管理后台导航" });
  for (const [label, path] of PAGES) {
    await nav.getByRole("link", { name: label, exact: true }).click();
    await expect(page).toHaveURL(new RegExp(`${path === "/" ? "/" : path}(\\?.*)?$`));
    await expect(page.getByRole("heading", { name: label, exact: true })).toBeVisible({ timeout: 15_000 });
  }
});

test("the overview leads with the platform status and links to its page", async () => {
  await page.goto(`${ADMIN}/`);
  const main = page.getByRole("main");
  await expect(main.getByText("平台状态").first()).toBeVisible();
  await expect(main.getByText("显卡使用")).toBeVisible();
  await main
    .getByRole("link", { name: /查看全部/ })
    .first()
    .click();
  await expect(page).toHaveURL(/\/status$/);
  for (const section of ["业务链路", "基础组件", "后台任务", "最近变化"]) {
    await expect(main.getByText(section, { exact: true })).toBeVisible();
  }
  await expect(main.getByText(/注册与登录/).first()).toBeVisible({ timeout: 90_000 });
  await expect(main).not.toHaveText(MECHANISM);

  await main.getByRole("button", { name: /存储/ }).click();
  const drawer = page.getByRole("dialog");
  await expect(drawer.getByText("诊断详情")).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(drawer).toBeHidden();
});

test("adding a node asks for the use and the host name only", async () => {
  await page.goto(`${ADMIN}/nodes`);
  await expect(page.getByRole("columnheader", { name: "类型" })).toBeVisible();
  await expect(page.getByRole("columnheader", { name: /节点池|池/ })).toHaveCount(0);
  await page.getByRole("button", { name: "添加节点" }).click();
  const dialog = page.getByRole("dialog", { name: "添加节点" });
  for (const use of ["专用型", "共享型", "CPU"]) {
    await expect(dialog.getByRole("radio", { name: new RegExp(use) })).toBeVisible();
  }
  await expect(dialog.getByLabel("主机名")).toBeVisible();
  await expect(dialog.getByRole("button", { name: "生成安装命令" })).toBeVisible();
  await expect(dialog).not.toHaveText(MECHANISM);
  await page.keyboard.press("Escape");
});

test("a public IP is added by its address, and the binding records filter by address, user and status", async () => {
  await page.goto(`${ADMIN}/public-ips`);
  await page.getByRole("button", { name: "添加地址", exact: true }).click();
  const dialog = page.getByRole("dialog", { name: "添加地址" });
  await expect(dialog.getByLabel("地址", { exact: true })).toBeVisible();
  await expect(dialog.getByLabel("内网地址")).toBeVisible();
  await expect(dialog).not.toHaveText(MECHANISM);
  await page.keyboard.press("Escape");
  await page.getByRole("tab", { name: "绑定记录" }).click();
  await expect(page).toHaveURL(/tab=records/);
  await expect(page.getByPlaceholder("用户 ID")).toBeVisible();
  await expect(page.getByRole("columnheader", { name: "释放原因" })).toBeVisible();
});

test("a new spec is a card, a type and a price; the share fields follow the type", async () => {
  await page.goto(`${ADMIN}/skus`);
  await page.getByRole("button", { name: "新建规格" }).click();
  const drawer = page.getByRole("dialog", { name: "新建规格" });
  await expect(drawer.getByText("显卡", { exact: true })).toBeVisible();
  await expect(drawer.getByText("单价", { exact: true })).toBeVisible();
  await expect(drawer.getByRole("spinbutton", { name: "每卡份数" })).toBeHidden();
  await drawer.getByRole("combobox").first().click();
  await page.locator(".ant-select-item-option").filter({ hasText: "RTX4090" }).click();
  await drawer.getByRole("radio", { name: /共享型/ }).check();
  await expect(drawer.getByRole("spinbutton", { name: "每卡份数" })).toBeVisible();
  await expect(drawer).not.toHaveText(MECHANISM);
  await page.keyboard.press("Escape");
});

test("an alert row says who and what to do, and acknowledging it takes it off the open list", async () => {
  await page.goto(`${ADMIN}/alerts`);
  const rows = page.locator("tr.ant-table-row").filter({ hasText: "管理员绑定了两步验证" });
  await expect(rows.first()).toBeVisible();
  const open = await rows.count();
  const row = rows.first();
  await expect(row).toContainText(SEED_ADMIN.username);
  await row.getByRole("button", { name: "处理说明" }).click();
  await expect(page.getByText("诊断详情").first()).toBeVisible();
  await row.getByRole("button", { name: /^确\s*认$/ }).click();
  await expect(rows).toHaveCount(open - 1);
});

test("operation records name the action, runtime logs say when they are not connected", async () => {
  await page.goto(`${ADMIN}/logs`);
  await page
    .locator(".ant-segmented-item")
    .filter({ hasText: /^登录$/ })
    .click();
  const bound = page.getByRole("row", { name: /绑定两步验证/ });
  await expect(bound.first()).toBeVisible();
  await expect(bound.first()).toContainText(SEED_ADMIN.username);
  await expect(page.getByRole("main")).not.toHaveText(/POST \/api\//);

  await page.getByRole("tab", { name: "运行日志" }).click();
  await expect(page).toHaveURL(/tab=runtime/);
  await expect(page.getByText("还没有接入日志查询")).toBeVisible();
});

test("quick help lists the page's topics and opens the article in place", async () => {
  await page.goto(`${ADMIN}/nodes`);
  await page.getByRole("button", { name: "帮助", exact: true }).click();
  const panel = page.getByRole("region", { name: "帮助" }).or(page.getByRole("dialog", { name: "帮助" }));
  await expect(panel.getByText("本页")).toBeVisible();
  await panel.getByRole("button", { name: "添加节点的步骤" }).click();
  await expect(panel.getByRole("heading", { name: "添加节点的步骤" })).toBeVisible();
  await expect(panel.getByRole("link", { name: "在帮助中心打开" })).toBeVisible();
  await panel.getByRole("button", { name: "关闭帮助" }).click();
});

test("settings is one page with sections; users keep the organization list", async () => {
  await page.goto(`${ADMIN}/settings?s=cluster`);
  await expect(page.getByRole("menuitem", { name: "集群接入" })).toBeVisible();
  await expect(page.getByLabel("Server 地址")).toBeVisible();

  await page.goto(`${ADMIN}/users?tab=orgs`);
  const orgs = page.getByRole("tabpanel", { name: "组织" });
  await expect(orgs.getByRole("columnheader", { name: "所有者" })).toBeVisible();
});

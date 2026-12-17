/** Public IP of a dedicated instance: bind (the first month is charged), restart to take the address, release.
 *  Skipped when the API offers no public IP (no free address added on the admin console) or no dedicated spec is in
 *  stock. */

import { expect, test } from "@playwright/test";

import { confirmOk, setupUser, uniqueEmail } from "./helpers";

test("public IP: bind, restart to take the address, release", async ({ page }) => {
  const token = await setupUser(page, "500");
  const auth = { Authorization: `Bearer ${token}` };
  const cfg = (await (await page.request.get("/api/v1/public-ips/config", { headers: auth })).json()) as {
    enabled: boolean;
    available: number;
  };
  test.skip(!cfg.enabled || cfg.available === 0, "no public IP is offered on this API");
  const skus = (await (await page.request.get("/api/v1/skus", { headers: auth })).json()) as {
    id: number;
    tier: string;
    available_count: number;
  }[];
  const sku = skus.find((s) => s.tier === "dedicated" && s.available_count > 0);
  test.skip(!sku, "no dedicated spec with stock");
  const keys = (await (await page.request.get("/api/v1/ssh-keys", { headers: auth })).json()) as { id: number }[];
  const created = await page.request.post("/api/v1/instances", {
    headers: { ...auth, "Idempotency-Key": uniqueEmail() },
    data: {
      sku_id: sku?.id,
      gpu_count: 1,
      name: "pub",
      image_ref: "registry.superdl.local/pytorch:2.9.0-cu128",
      ssh_key_ids: keys.map((k) => k.id),
    },
  });
  expect(created.status(), await created.text()).toBe(202);
  const { uuid } = (await created.json()) as { uuid: string };

  const status = async () =>
    ((await (await page.request.get(`/api/v1/instances/${uuid}`, { headers: auth })).json()) as { status: string })
      .status;
  await expect.poll(status, { timeout: 90_000 }).toBe("running");

  await page.goto(`/instances/${uuid}?tab=access`);
  const card = page.locator(".ant-card").filter({ has: page.getByText("公网 IP", { exact: true }) });
  await card.getByRole("button", { name: "绑定公网 IP" }).click();
  const bind = page.getByRole("dialog", { name: /绑定公网 IP/ });
  await expect(bind.getByText("解绑不退款")).toBeVisible();
  await bind.getByRole("button", { name: "确认绑定" }).click();
  await expect(card.getByText("重启实例后生效")).toBeVisible({ timeout: 15_000 });

  const restarted = await page.request.post(`/api/v1/instances/${uuid}/restart`, { headers: auth });
  expect(restarted.ok(), await restarted.text()).toBeTruthy();
  await expect(card.getByText("已生效")).toBeVisible({ timeout: 120_000 });
  await expect(card.getByText(/^全部,.+除外$/)).toBeVisible();
  const instance = (await (await page.request.get(`/api/v1/instances/${uuid}`, { headers: auth })).json()) as {
    public_ip: { address: string };
  };
  await expect(page.getByText(`ssh root@${instance.public_ip.address}`)).toBeVisible({ timeout: 30_000 });

  await card.getByRole("button", { name: /^解\s*绑$/ }).click();
  await confirmOk(page);
  await expect(card.getByText("实例停止或重启后释放")).toBeVisible({ timeout: 15_000 });
  const stopped = await page.request.post(`/api/v1/instances/${uuid}/stop`, { headers: auth });
  expect(stopped.ok(), await stopped.text()).toBeTruthy();
  await expect(card.getByRole("button", { name: "绑定公网 IP" })).toBeVisible({ timeout: 90_000 });
});

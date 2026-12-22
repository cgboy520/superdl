/** Data-disk deletion (name input and data-erasure checkbox) and the "add storage" dialog's expand / new choice. */
import type { DiskOut } from "@superdl/api-client";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { App } from "antd";
import type { ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AddStorageModal, DeleteDiskModal } from "./_console.storage";

const { realName, createMutate, updateMutate, deleteMutate } = vi.hoisted(() => ({
  realName: { missing: false },
  createMutate: vi.fn(),
  updateMutate: vi.fn(),
  deleteMutate: vi.fn(),
}));

vi.mock("../api/mutations", () => ({
  useCreateDisk: () => ({ mutate: createMutate, isPending: false }),
  useUpdateDisk: () => ({ mutate: updateMutate, isPending: false }),
  useDeleteDisk: () => ({ mutate: deleteMutate, isPending: false }),
}));

vi.mock("../api/queries", () => ({
  useDisks: () => ({ data: [] }),
  usePolicies: () => ({ data: { disk_min_gb: 10, disk_max_gb: 2000, disk_price_gb_month: "0.0350" } }),
}));

vi.mock("../lib/useRealName", () => ({ useRealName: () => realName }));

vi.mock("../lib/useHere", () => ({ useHere: () => "/storage" }));

vi.mock("@tanstack/react-router", async (importOriginal) => ({
  ...(await importOriginal<object>()),
  Link: ({ to, children }: { to: string; children: ReactNode }) => <a href={to}>{children}</a>,
}));

const DISK = { uuid: "d-1", name: "train-data", size_gb: 500 } as DiskOut;
const DATA_DISK = {
  uuid: "d-2",
  name: "datasets",
  size_gb: 100,
  mount_path: "/data",
  status: "active",
  price_gb_month: "0.0350",
} as DiskOut;

beforeEach(() => {
  vi.clearAllMocks();
  realName.missing = false;
});

describe("DeleteDiskModal", () => {
  it("unlocks delete only once the disk name is typed and the erasure box is ticked", async () => {
    const user = userEvent.setup();
    render(
      <App>
        <DeleteDiskModal disk={DISK} onClose={vi.fn()} />
      </App>,
    );
    const dialog = await screen.findByRole("dialog");
    const confirm = within(dialog).getByRole("button", { name: "确认删除" }); // cjk-ok
    expect(confirm).toBeDisabled();
    await user.type(within(dialog).getByPlaceholderText("train-data"), "train-data");
    expect(confirm).toBeDisabled();
    await user.click(within(dialog).getByRole("checkbox"));
    expect(confirm).toBeEnabled();
    await user.click(confirm);
    expect(deleteMutate).toHaveBeenCalledWith("d-1");
  });
});

describe("AddStorageModal", () => {
  it("without a /data disk there is nothing to choose: the form creates a disk at /data", async () => {
    const user = userEvent.setup();
    render(
      <App>
        <AddStorageModal open disks={[]} onClose={vi.fn()} />
      </App>,
    );
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).queryByRole("radio")).toBeNull();
    expect(within(dialog).getByLabelText("挂载位置")).toHaveValue("/data"); // cjk-ok
    await user.click(within(dialog).getByRole("button", { name: /^创\s*建$/ })); // cjk-ok
    const sent = createMutate.mock.calls[0]?.[0] as { body: { mount_path: string; size_gb: number } };
    expect(sent.body).toMatchObject({ mount_path: "/data", size_gb: 10 });
  });

  it("unverified: said before anything is filled in, and nothing is sent", async () => {
    realName.missing = true;
    render(
      <App>
        <AddStorageModal open disks={[]} onClose={vi.fn()} />
      </App>,
    );
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByRole("link", { name: "去认证" })).toHaveAttribute("href", "/settings"); // cjk-ok
    expect(within(dialog).getByRole("button", { name: /^创\s*建$/ })).toBeDisabled(); // cjk-ok
  });

  it("with a /data disk the default is expanding it by 50 GB; the new-disk form is the other choice", async () => {
    const user = userEvent.setup();
    render(
      <App>
        <AddStorageModal open disks={[DATA_DISK]} onClose={vi.fn()} />
      </App>,
    );
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getAllByRole("radio")).toHaveLength(2);
    await user.click(within(dialog).getByRole("button", { name: "确认扩容到 150 GB" })); // cjk-ok
    expect(updateMutate).toHaveBeenCalledWith({ uuid: "d-2", body: { size_gb: 150 } });
    expect(createMutate).not.toHaveBeenCalled();
  });
});

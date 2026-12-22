/** "Generate a key": only the public half may reach the API, and the user must get the file. */
import type { SshKeyOut } from "@superdl/api-client";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { App } from "antd";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import { GenerateKey } from "./GenerateKey";

const addKey = vi.hoisted(() => vi.fn<(body: { name: string; public_key: string }) => Promise<SshKeyOut>>());

vi.mock("../../api/mutations", () => ({ useAddSshKey: () => ({ mutateAsync: addKey }) }));
vi.mock("../../features/help/HelpLink", () => ({ HelpLink: () => null }));

const GENERATE = "生成密钥"; // cjk-ok
const DOWNLOADED = /^私钥已下载:ssh-key-.*\.pem$/; // cjk-ok

const files: Blob[] = [];
const show = (onAdded = vi.fn()) => {
  render(
    <App>
      <GenerateKey offered onAdded={onAdded} />
    </App>,
  );
  return onAdded;
};

beforeEach(() => {
  files.length = 0;
  addKey.mockReset();
  URL.createObjectURL = (blob) => {
    files.push(blob as Blob);
    return "blob:key";
  };
  URL.revokeObjectURL = () => undefined;
  vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => undefined);
});

afterEach(() => {
  vi.restoreAllMocks();
});

it("uploads the public key only and downloads the private key", async () => {
  addKey.mockResolvedValue({ id: 9 } as SshKeyOut);
  const onAdded = show();
  fireEvent.click(await screen.findByRole("button", { name: GENERATE }));
  expect(await screen.findByText(DOWNLOADED)).toBeInTheDocument();
  expect(onAdded).toHaveBeenCalledWith({ id: 9 });
  const sent = JSON.stringify(addKey.mock.calls);
  expect(sent).toContain("ssh-ed25519 ");
  expect(sent).not.toContain("PRIVATE");
  expect(files).toHaveLength(1);
});

it("a key the API refused is not downloaded: it would open nothing", async () => {
  addKey.mockRejectedValue(new Error("limit"));
  const onAdded = show();
  fireEvent.click(await screen.findByRole("button", { name: GENERATE }));
  await waitFor(() => expect(addKey).toHaveBeenCalled());
  expect(files).toHaveLength(0);
  expect(onAdded).not.toHaveBeenCalled();
});

it("is absent where the browser cannot make the key", async () => {
  const generateKey = vi.spyOn(crypto.subtle, "generateKey").mockRejectedValue(new Error("NotSupportedError"));
  show();
  await waitFor(() => expect(generateKey).toHaveBeenCalled());
  await Promise.resolve();
  expect(screen.queryByRole("button", { name: GENERATE })).toBeNull();
});

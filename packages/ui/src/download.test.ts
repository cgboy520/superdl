import { describe, expect, it } from "vitest";

import { base64ToBytes, fileToBase64 } from "./download";

describe("base64 files", () => {
  it("round-trips the bytes a download saves and an upload sends", async () => {
    const bytes = new Uint8Array([0x25, 0x50, 0x44, 0x46, 0x2d, 0x00, 0xff]);
    const encoded = await fileToBase64(new Blob([bytes]));
    expect(encoded).not.toContain(",");
    expect(Array.from(base64ToBytes(encoded))).toEqual(Array.from(bytes));
  });
});

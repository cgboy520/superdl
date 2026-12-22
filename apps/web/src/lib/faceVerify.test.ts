/** Face verification phone helpers: MetaInfo read-out and the QR token hand-over. */
import { afterEach, describe, expect, it, vi } from "vitest";

import { faceVerifyMetaInfo, forgetScanToken, readScanToken, takeScanToken } from "./faceVerify";

afterEach(() => {
  vi.unstubAllGlobals();
  delete window.getMetaInfo;
});

describe("faceVerifyMetaInfo", () => {
  it("returns the provider object as JSON once the guard token is filled in", async () => {
    let calls = 0;
    window.getMetaInfo = () => {
      calls += 1;
      return { deviceType: "web", guardToken: calls < 3 ? "" : "tok" };
    };
    const meta = await faceVerifyMetaInfo();
    expect(JSON.parse(meta)).toEqual({ deviceType: "web", guardToken: "tok" });
    expect(calls).toBe(3);
  });

  it("passes a string MetaInfo through unchanged", async () => {
    window.getMetaInfo = () => '{"guardToken":"x"}';
    expect(await faceVerifyMetaInfo()).toBe('{"guardToken":"x"}');
  });
});

describe("takeScanToken", () => {
  it("moves the token from the fragment into sessionStorage and drops the fragment from the URL", () => {
    window.history.replaceState(null, "", "/kyc/scan#enc:v2:abc:x%2By%3D");
    expect(takeScanToken()).toBe("enc:v2:abc:x+y=");
    expect(window.location.hash).toBe("");
    expect(readScanToken()).toBe("enc:v2:abc:x+y=");
    expect(takeScanToken()).toBe("enc:v2:abc:x+y=");
    forgetScanToken();
    expect(readScanToken()).toBeNull();
  });
});

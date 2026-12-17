/** Face verification phone helpers: device detection, MetaInfo read-out and the QR token hand-over. */
import { afterEach, describe, expect, it, vi } from "vitest";

import { faceVerifyDevice, faceVerifyMetaInfo, forgetScanToken, readScanToken, takeScanToken } from "./faceVerify";

afterEach(() => {
  vi.unstubAllGlobals();
  delete window.getMetaInfo;
});

describe("faceVerifyDevice", () => {
  it("phones and iPads get the mobile page, desktops the PC page", () => {
    const cases: [string, number, "pc" | "mobile"][] = [
      ["Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) Mobile/15E148", 5, "mobile"],
      ["Mozilla/5.0 (Linux; Android 15; Pixel 9) Mobile Safari/537.36", 5, "mobile"],
      ["Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) Safari/605.1.15", 5, "mobile"],
      ["Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) Chrome/140.0", 0, "pc"],
      ["Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/140.0", 0, "pc"],
    ];
    for (const [userAgent, maxTouchPoints, expected] of cases) {
      vi.stubGlobal("navigator", { userAgent, maxTouchPoints });
      expect(faceVerifyDevice()).toBe(expected);
    }
  });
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

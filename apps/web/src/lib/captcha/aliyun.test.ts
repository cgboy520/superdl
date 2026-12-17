/** Aliyun Captcha 2.0 popup wiring: the popup opens only after `getInstance` (the SDK initialises
 *  asynchronously), the token comes from `success`, a dismissed popup, an initialisation error and
 *  a stalled initialisation reject, and the next request re-initialises the widget. */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { INIT_TIMEOUT_MS, requestAliyunToken } from "./aliyun";
import { CaptchaDismissedError } from "./dismissed";

type Options = Record<string, (arg?: unknown) => void> & { SceneId?: string };
const cfg = { enabled: true, provider: "aliyun", site_key: null, scene_id: "scene1", prefix: "pfx1" } as const;

let inits: Options[] = [];
let onClick: (() => void) | null = null;
let ready = false;
let clicksBeforeReady = 0;
const listener = (e: MouseEvent) => {
  if ((e.target as HTMLElement).id !== "superdl-aliyun-captcha-trigger") return;
  if (!ready) {
    clicksBeforeReady += 1;
    return;
  }
  onClick?.();
};

beforeEach(() => {
  inits = [];
  ready = false;
  clicksBeforeReady = 0;
  window.initAliyunCaptcha = (options) => {
    const o = options as Options;
    inits.push(o);
    setTimeout(() => {
      ready = true;
      o.getInstance?.({});
    }, 20);
  };
  document.addEventListener("click", listener);
});

afterEach(() => {
  onClick = null;
  document.removeEventListener("click", listener);
  delete window.initAliyunCaptcha;
});

describe("requestAliyunToken", () => {
  it("resolves the success parameter and re-initialises for the next challenge", async () => {
    onClick = () => inits.at(-1)?.success?.("verify-param-1");
    await expect(requestAliyunToken(cfg)).resolves.toBe("verify-param-1");
    expect(clicksBeforeReady).toBe(0);
    expect(inits).toHaveLength(1);
    expect(inits[0]?.SceneId).toBe("scene1");
    expect(typeof inits[0]?.captchaVerifyParam).toBe("undefined");
    onClick = () => inits.at(-1)?.success?.("verify-param-2");
    ready = false;
    await expect(requestAliyunToken(cfg)).resolves.toBe("verify-param-2");
    expect(clicksBeforeReady).toBe(0);
    expect(inits).toHaveLength(2);
  });

  it("rejects with CaptchaDismissedError when the user closes the popup", async () => {
    onClick = () => inits.at(-1)?.onClose?.("userDismiss");
    await expect(requestAliyunToken({ ...cfg, scene_id: "scene2" })).rejects.toBeInstanceOf(CaptchaDismissedError);
  });

  it("rejects when the widget reports an initialisation error", async () => {
    window.initAliyunCaptcha = (options) => {
      const o = options as Options;
      inits.push(o);
      setTimeout(() => o.onError?.({ code: "Network", msg: "x" }), 20);
    };
    const err = await requestAliyunToken({ ...cfg, scene_id: "scene3" }).catch((e: unknown) => e);
    expect(err).toBeInstanceOf(Error);
    expect(err).not.toBeInstanceOf(CaptchaDismissedError);
  });

  it("fails a stalled initialisation and lets the next request re-initialise", async () => {
    vi.useFakeTimers();
    try {
      window.initAliyunCaptcha = (options) => {
        inits.push(options as Options);
      };
      const stalled = requestAliyunToken({ ...cfg, scene_id: "scene4" }).catch((e: unknown) => e);
      await vi.advanceTimersByTimeAsync(INIT_TIMEOUT_MS + 1);
      expect(await stalled).toBeInstanceOf(Error);
      window.initAliyunCaptcha = (options) => {
        const o = options as Options;
        inits.push(o);
        setTimeout(() => {
          ready = true;
          o.getInstance?.({});
        }, 20);
      };
      onClick = () => inits.at(-1)?.success?.("verify-param-4");
      const next = requestAliyunToken({ ...cfg, scene_id: "scene4" });
      await vi.advanceTimersByTimeAsync(50);
      await expect(next).resolves.toBe("verify-param-4");
      expect(inits).toHaveLength(2);
    } finally {
      vi.useRealTimers();
    }
  });
});

/** Aliyun Captcha 2.0 popup wiring: the token comes from `success`, a dismissed popup and an
 *  initialisation error reject at once, and a passed challenge re-initialises the widget. */
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import { requestAliyunToken } from "./aliyun";
import { CaptchaDismissedError } from "./dismissed";

type Options = Record<string, (arg?: unknown) => void> & { SceneId?: string };
const cfg = { enabled: true, provider: "aliyun", site_key: null, scene_id: "scene1", prefix: "pfx1" } as const;

let inits: Options[] = [];
let onClick: (() => void) | null = null;
const listener = (e: MouseEvent) => {
  if ((e.target as HTMLElement).id === "superdl-aliyun-captcha-trigger") onClick?.();
};

beforeEach(() => {
  inits = [];
  window.initAliyunCaptcha = (options) => {
    inits.push(options as Options);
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
    expect(inits).toHaveLength(1);
    expect(inits[0]?.SceneId).toBe("scene1");
    expect(typeof inits[0]?.captchaVerifyParam).toBe("undefined");
    onClick = () => inits.at(-1)?.success?.("verify-param-2");
    await expect(requestAliyunToken(cfg)).resolves.toBe("verify-param-2");
    expect(inits).toHaveLength(2);
  });

  it("rejects with CaptchaDismissedError when the user closes the popup", async () => {
    onClick = () => inits.at(-1)?.onClose?.("userDismiss");
    await expect(requestAliyunToken({ ...cfg, scene_id: "scene2" })).rejects.toBeInstanceOf(CaptchaDismissedError);
  });

  it("rejects when the widget reports an initialisation error", async () => {
    onClick = () => inits.at(-1)?.onError?.({ code: "Network", msg: "x" });
    const err = await requestAliyunToken({ ...cfg, scene_id: "scene3" }).catch((e: unknown) => e);
    expect(err).toBeInstanceOf(Error);
    expect(err).not.toBeInstanceOf(CaptchaDismissedError);
  });
});

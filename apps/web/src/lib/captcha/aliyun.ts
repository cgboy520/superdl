/** Aliyun Captcha 2.0 (web, popup mode): loads the SDK on demand, waits for `getInstance` (the SDK
 *  initialises asynchronously; a click before it is ignored), then opens the popup and resolves the
 *  `success` callback's verify parameter; initialisation errors and a dismissed popup reject at
 *  once. A passed challenge re-initialises the widget for the next one. Hosts the SDK reaches are in
 *  the web CSP (deploy/app/security-headers-web-csp.conf). */
import type { CaptchaConfigOut } from "@superdl/api-client";

import { CaptchaDismissedError } from "./dismissed";
import { CAPTCHA_TIMEOUT_MS } from "./index";

const SDK_URL = "https://o.alicdn.com/captcha-frontend/aliyunCaptcha/AliyunCaptcha.js";
/** Longest wait for the SDK to report its instance; then the request fails and the next one re-initialises. */
export const INIT_TIMEOUT_MS = 15_000;
const TRIGGER_ID = "superdl-aliyun-captcha-trigger";
const BOX_ID = "superdl-aliyun-captcha-box";

declare global {
  interface Window {
    initAliyunCaptcha?: (options: Record<string, unknown>) => void;
  }
}

interface Pending {
  resolve: (token: string) => void;
  reject: (err: Error) => void;
  timer: ReturnType<typeof setTimeout>;
}

let sdkReady: Promise<void> | null = null;
/** `scene_id/prefix` the widget was initialised with; a change or a passed challenge re-initialises it. */
let initializedFor: string | null = null;
/** Resolves once the SDK reports the initialised instance. */
let instanceReady: Promise<void> | null = null;
let pending: Pending | null = null;
let queue: Promise<unknown> = Promise.resolve();

function loadSdk(): Promise<void> {
  if (typeof window.initAliyunCaptcha === "function") return Promise.resolve();
  sdkReady ??= new Promise<void>((resolve, reject) => {
    const script = document.createElement("script");
    script.src = SDK_URL;
    script.async = true;
    script.onload = () => resolve();
    script.onerror = () => {
      sdkReady = null;
      reject(new Error("captcha sdk load failed"));
    };
    document.head.appendChild(script);
  });
  return sdkReady;
}

function ensureContainers(): void {
  document.getElementById(BOX_ID)?.replaceChildren();
  if (!document.getElementById(TRIGGER_ID)) {
    const trigger = document.createElement("button");
    trigger.id = TRIGGER_ID;
    trigger.type = "button";
    trigger.style.display = "none";
    document.body.appendChild(trigger);
  }
  if (!document.getElementById(BOX_ID)) {
    const box = document.createElement("div");
    box.id = BOX_ID;
    document.body.appendChild(box);
  }
}

function settle(outcome: { token: string } | { error: Error }): void {
  const p = pending;
  if (!p) return;
  pending = null;
  clearTimeout(p.timer);
  if ("token" in outcome) p.resolve(outcome.token);
  else p.reject(outcome.error);
}

async function init(cfg: CaptchaConfigOut): Promise<void> {
  const key = `${cfg.scene_id ?? ""}/${cfg.prefix ?? ""}`;
  if (initializedFor === key && instanceReady) return instanceReady;
  await loadSdk();
  const initFn = window.initAliyunCaptcha;
  if (typeof initFn !== "function") {
    throw new Error("captcha sdk unavailable");
  }
  ensureContainers();
  let ready: () => void = () => undefined;
  let failed: (err: Error) => void = () => undefined;
  instanceReady = new Promise<void>((resolve, reject) => {
    ready = resolve;
    failed = reject;
  });
  const current = instanceReady;
  current.catch(() => undefined);
  const forget = () => {
    if (instanceReady === current) {
      instanceReady = null;
      initializedFor = null;
    }
  };
  const timer = setTimeout(() => {
    forget();
    failed(new Error("captcha init timeout"));
  }, INIT_TIMEOUT_MS);
  current.then(
    () => clearTimeout(timer),
    () => clearTimeout(timer),
  );
  initFn({
    SceneId: cfg.scene_id,
    prefix: cfg.prefix,
    mode: "popup",
    element: `#${BOX_ID}`,
    button: `#${TRIGGER_ID}`,
    success: (param: string) => {
      initializedFor = null;
      instanceReady = null;
      settle({ token: param });
    },
    fail: () => undefined,
    onError: () => {
      forget();
      failed(new Error("captcha init failed"));
      settle({ error: new Error("captcha init failed") });
    },
    onClose: (reason: string) => {
      if (reason === "userDismiss") settle({ error: new CaptchaDismissedError() });
    },
    getInstance: () => ready(),
    slideStyle: { width: 360, height: 40 },
    language: document.documentElement.lang.startsWith("en") ? "en" : "cn",
    region: "cn",
  });
  if (instanceReady === current) initializedFor = key;
  return current;
}

async function acquire(cfg: CaptchaConfigOut): Promise<string> {
  await init(cfg);
  return new Promise<string>((resolve, reject) => {
    pending = {
      resolve,
      reject,
      timer: setTimeout(() => settle({ error: new Error("captcha verify timeout") }), CAPTCHA_TIMEOUT_MS),
    };
    document.getElementById(TRIGGER_ID)?.click();
  });
}

/** One challenge at a time: a second request waits for the first to settle. */
export function requestAliyunToken(cfg: CaptchaConfigOut): Promise<string> {
  const run = queue.then(
    () => acquire(cfg),
    () => acquire(cfg),
  );
  queue = run.catch(() => undefined);
  return run;
}

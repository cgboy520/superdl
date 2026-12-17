/** Aliyun financial-grade face verification, browser side: the provider script supplies MetaInfo
 *  for the start call (CSP script-src allows https://o.alicdn.com/yd-cloudauth/). */

declare global {
  interface Window {
    getMetaInfo?: () => unknown;
  }
}

const SDK_URL = "https://o.alicdn.com/yd-cloudauth/cloudauth-cdn/jsvm_all.js";

let loading: Promise<void> | null = null;

function loadSdk(): Promise<void> {
  if (window.getMetaInfo) return Promise.resolve();
  loading ??= new Promise<void>((resolve, reject) => {
    const script = document.createElement("script");
    script.src = SDK_URL;
    script.async = true;
    script.onload = () => resolve();
    script.onerror = () => {
      script.remove();
      loading = null;
      reject(new Error("face verification script failed to load"));
    };
    document.head.appendChild(script);
  });
  return loading;
}

/** Loads the script ahead of the submit; failures surface on the submit. */
export function preloadFaceVerify(): void {
  loadSdk().catch(() => undefined);
}

function readMetaInfo(): string {
  const meta = window.getMetaInfo?.();
  if (meta === undefined || meta === null) throw new Error("getMetaInfo returned nothing");
  return typeof meta === "string" ? meta : JSON.stringify(meta);
}

/** MetaInfo of this browser as the JSON string the start call takes; waits up to 3 s for the
 *  device guard token the script's second file fills in. */
export async function faceVerifyMetaInfo(): Promise<string> {
  await loadSdk();
  const deadline = Date.now() + 3000;
  let meta = readMetaInfo();
  while (!meta.includes('"guardToken":"') || meta.includes('"guardToken":""')) {
    if (Date.now() > deadline) break;
    await new Promise((r) => setTimeout(r, 100));
    meta = readMetaInfo();
  }
  return meta;
}

/** Provider page type: phones and tablets (iPadOS reports a Mac) get the mobile page. */
export function faceVerifyDevice(): "pc" | "mobile" {
  const ua = navigator.userAgent;
  if (/Android|iPhone|iPad|iPod|Mobile|HarmonyOS/i.test(ua)) return "mobile";
  return ua.includes("Macintosh") && navigator.maxTouchPoints > 1 ? "mobile" : "pc";
}

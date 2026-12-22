/** Aliyun financial-grade face verification, phone side: the provider script supplies MetaInfo
 *  for the scan start call (CSP script-src allows https://o.alicdn.com/yd-cloudauth/); the QR
 *  token travels in the URL fragment and is kept in sessionStorage across the provider page. */

import { inSitePath } from "./returnTo";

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

const SCAN_TOKEN_KEY = "superdl.kyc.scanToken";

/** Moves the QR token from the URL fragment into sessionStorage and drops the fragment. */
export function takeScanToken(): string | null {
  const fromHash = decodeURIComponent(window.location.hash.slice(1));
  if (fromHash) {
    sessionStorage.setItem(SCAN_TOKEN_KEY, fromHash);
    window.history.replaceState(window.history.state, "", window.location.pathname);
  }
  return sessionStorage.getItem(SCAN_TOKEN_KEY);
}

export function readScanToken(): string | null {
  return sessionStorage.getItem(SCAN_TOKEN_KEY);
}

export function forgetScanToken(): void {
  sessionStorage.removeItem(SCAN_TOKEN_KEY);
}

const AUTO_START_KEY = "superdl.kyc.autoStart";
const NEXT_KEY = "superdl.kyc.next";

/** The form was submitted on this phone: the phone page starts the face check without a second
 *  tap, and its last page offers the way to `next`. */
export function requestAutoStart(next: string | undefined): void {
  sessionStorage.setItem(AUTO_START_KEY, "1");
  if (next === undefined) sessionStorage.removeItem(NEXT_KEY);
  else sessionStorage.setItem(NEXT_KEY, next);
}

export function nextAfterVerify(): string | undefined {
  return inSitePath(sessionStorage.getItem(NEXT_KEY));
}

export function autoStartRequested(): boolean {
  return sessionStorage.getItem(AUTO_START_KEY) === "1";
}

/** Called as the start begins, so that coming back from the provider page does not start again. */
export function forgetAutoStart(): void {
  sessionStorage.removeItem(AUTO_START_KEY);
}

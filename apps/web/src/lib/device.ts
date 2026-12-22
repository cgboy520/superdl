/** Phones and tablets (iPadOS reports a Mac): the camera is on this device, its screen cannot be scanned by itself. */
export function isHandheld(): boolean {
  const ua = navigator.userAgent;
  if (/Android|iPhone|iPad|iPod|Mobile|HarmonyOS/i.test(ua)) return true;
  return ua.includes("Macintosh") && navigator.maxTouchPoints > 1;
}

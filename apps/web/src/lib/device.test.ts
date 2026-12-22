/** Device detection: a phone that is taken for a computer is asked to scan its own screen. */
import { afterEach, expect, it, vi } from "vitest";

import { isHandheld } from "./device";

afterEach(() => {
  vi.unstubAllGlobals();
});

it.each<[string, number, boolean]>([
  ["Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) Mobile/15E148", 5, true],
  ["Mozilla/5.0 (Linux; Android 15; Pixel 9) Mobile Safari/537.36", 5, true],
  ["Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) Safari/605.1.15", 5, true],
  ["Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) Chrome/140.0", 0, false],
  ["Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/140.0", 0, false],
])("%s with %i touch points", (userAgent, maxTouchPoints, expected) => {
  vi.stubGlobal("navigator", { userAgent, maxTouchPoints });
  expect(isHandheld()).toBe(expected);
});

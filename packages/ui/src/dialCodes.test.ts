import { describe, expect, it } from "vitest";

import {
  classifyHandleInput,
  composeE164,
  defaultDialCode,
  DIAL_CODES,
  handleInputValue,
  splitE164,
} from "./dialCodes";

describe("dial codes", () => {
  it("compose and split round-trip through the longest matching dial code", () => {
    expect(composeE164("86", "138 0000 1111")).toBe("+8613800001111");
    expect(splitE164("+8613800001111")).toEqual({ dial: "86", national: "13800001111" });
    expect(splitE164("+85212345678")).toEqual({ dial: "852", national: "12345678" });
    expect(composeE164("1", "")).toBeNull();
    expect(composeE164("86", "0")).toBeNull();
    expect(splitE164("13800001111")).toBeNull();
  });

  it("list has unique dial codes", () => {
    expect(new Set(DIAL_CODES.map((d) => d.dial)).size).toBe(DIAL_CODES.length);
  });
});

describe("account box input", () => {
  it("reads digits as a national number, a leading plus as international, the rest as text", () => {
    expect(classifyHandleInput("  ")).toBe("empty");
    expect(classifyHandleInput("138 0000-1111")).toBe("national");
    expect(classifyHandleInput("+65 8123 4567")).toBe("international");
    expect(classifyHandleInput("a@b.co")).toBe("text");
    expect(classifyHandleInput("lab.alice")).toBe("text");
  });

  it("emits E.164 for phone numbers and leaves an unfinished number as typed", () => {
    expect(handleInputValue("138 0000 1111", "86")).toBe("+8613800001111");
    expect(handleInputValue("+65 8123 4567", "86")).toBe("+6581234567");
    expect(handleInputValue(" A@b.co ", "86")).toBe("A@b.co");
    expect(handleInputValue("138", "86")).toBe("138");
    expect(handleInputValue("", "86")).toBeUndefined();
  });

  it("defaults to +86 under a Chinese UI, the browser region otherwise, and never leaves the allowed set", () => {
    expect(defaultDialCode("zh-CN", [], "en-SG")).toBe("86");
    expect(defaultDialCode("en-US", [], "en-SG")).toBe("65");
    expect(defaultDialCode("en-US", [], "en")).toBe("1");
    expect(defaultDialCode("en-US", ["86"], "en-SG")).toBe("86");
    expect(defaultDialCode("zh-CN", ["65"], "zh-CN")).toBe("65");
  });
});

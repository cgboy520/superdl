/** The user closed the challenge: callers stay silent instead of reporting a failure. */
export class CaptchaDismissedError extends Error {
  constructor() {
    super("captcha dismissed");
    this.name = "CaptchaDismissedError";
  }
}

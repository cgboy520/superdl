/** The QR code on screen, kept for this browser tab so that a reload shows it again. The URL
 *  carries the encrypted token only; the account id keeps it from the next person who signs in. */

const KEY = "superdl.web.kycQr";

export interface QrAttempt {
  userId: number;
  scanUrl: string;
  expiresAt: string;
}

export function readQrAttempt(userId: number): QrAttempt | null {
  try {
    const raw = JSON.parse(sessionStorage.getItem(KEY) ?? "null") as Partial<QrAttempt> | null;
    if (raw?.userId !== userId || typeof raw.scanUrl !== "string" || typeof raw.expiresAt !== "string") return null;
    return { userId, scanUrl: raw.scanUrl, expiresAt: raw.expiresAt };
  } catch {
    return null;
  }
}

export function saveQrAttempt(attempt: QrAttempt): void {
  try {
    sessionStorage.setItem(KEY, JSON.stringify(attempt));
  } catch {
    /* storage unavailable: a reload asks for the form again */
  }
}

export function forgetQrAttempt(): void {
  sessionStorage.removeItem(KEY);
}

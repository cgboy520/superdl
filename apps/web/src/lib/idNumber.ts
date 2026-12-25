const WEIGHTS = [7, 9, 10, 5, 8, 4, 2, 1, 6, 3, 7, 9, 10, 5, 8, 4, 2];
const CHECK_CHARS = "10X98765432";

export const ID_NUMBER_RE = /^\d{17}[\dXx]$/;
/** Full years of age identity verification requires (the API refuses younger holders). */
export const KYC_MIN_AGE = 14;

/** Birth date in characters 7-14 as [year, month, day]; null when it is not a calendar date. */
function birthDate(value: string): [number, number, number] | null {
  const [y, m, d] = [Number(value.slice(6, 10)), Number(value.slice(10, 12)), Number(value.slice(12, 14))];
  const at = new Date(Date.UTC(2000, 0, 1));
  at.setUTCFullYear(y, m - 1, d);
  return at.getUTCFullYear() === y && at.getUTCMonth() === m - 1 && at.getUTCDate() === d ? [y, m, d] : null;
}

/** 18-character PRC resident ID: shape, birth date and check character (same rule as the API's `regions/cn.py`). */
export function isIdNumber(value: string): boolean {
  if (!ID_NUMBER_RE.test(value) || birthDate(value) === null) return false;
  const total = WEIGHTS.reduce((sum, w, i) => sum + w * Number(value[i]), 0);
  return CHECK_CHARS[total % 11] === value[17]?.toUpperCase();
}

/** Whether the holder of a valid number has reached KYC_MIN_AGE on the given local day. */
export function isOldEnough(value: string, today: Date = new Date()): boolean {
  const born = birthDate(value);
  if (born === null) return false;
  const [y, m, d] = born;
  return today >= new Date(y + KYC_MIN_AGE, m - 1, d);
}

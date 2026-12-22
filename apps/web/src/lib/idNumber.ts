const WEIGHTS = [7, 9, 10, 5, 8, 4, 2, 1, 6, 3, 7, 9, 10, 5, 8, 4, 2];
const CHECK_CHARS = "10X98765432";

export const ID_NUMBER_RE = /^\d{17}[\dXx]$/;

/** 18-character PRC resident ID: shape plus the check character (same rule as the API's `regions/cn.py`). */
export function isIdNumber(value: string): boolean {
  if (!ID_NUMBER_RE.test(value)) return false;
  const total = WEIGHTS.reduce((sum, w, i) => sum + w * Number(value[i]), 0);
  return CHECK_CHARS[total % 11] === value[17]?.toUpperCase();
}

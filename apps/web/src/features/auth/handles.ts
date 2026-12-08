import { E164_RE, EMAIL_RE } from "@superdl/ui";

const TENANT_CODE_RE = /^[a-z][a-z0-9-]{1,19}$/;
const MEMBER_NAME_RE = /^[a-z0-9][a-z0-9_-]{0,31}$/;
const LAST_TENANT_KEY = "superdl.web.tenantCode";

export const isEmail = (value: string): boolean => EMAIL_RE.test(value);
export const isPhone = (value: string): boolean => E164_RE.test(value);
export const isTenantCode = (value: string): boolean => TENANT_CODE_RE.test(value.trim().toLowerCase());
export const isMemberName = (value: string): boolean => MEMBER_NAME_RE.test(value.trim().toLowerCase());

/** Sign-in handle of an account a tenant created: `<tenant code>.<name>`. */
export function memberHandle(tenantCode: string, name: string): string {
  return `${tenantCode.trim()}.${name.trim()}`.toLowerCase();
}

/** Tenant code of the last member sign-in on this browser. */
export function lastTenantCode(): string {
  try {
    return localStorage.getItem(LAST_TENANT_KEY) ?? "";
  } catch {
    return "";
  }
}

export function rememberTenantCode(tenantCode: string): void {
  try {
    localStorage.setItem(LAST_TENANT_KEY, tenantCode.trim().toLowerCase());
  } catch {
    /* storage unavailable */
  }
}

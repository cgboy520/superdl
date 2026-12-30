/** Site name set by the operator, else the built-in one; empty until the admin API has answered. */

import { useSiteConfig } from "../api";

const DEFAULT_SITE_NAME = "SuperDL";

export function useSiteName(): string {
  const { data: site } = useSiteConfig();
  return site ? site.site_name || DEFAULT_SITE_NAME : "";
}

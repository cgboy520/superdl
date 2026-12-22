/** Whether this account has to verify its identity before it can pay or create anything: the same
 *  conditions as the API's check. A failed /site-config keeps the requirement, as the API does. */

import { useMe, usePolicies, useSiteConfig } from "../api/queries";

export interface RealName {
  /** The deployment asks this account for a verified identity */
  required: boolean;
  /** Required and not verified yet */
  missing: boolean;
  /** The answer no longer depends on a query in flight */
  settled: boolean;
}

export function useRealName(): RealName {
  const meQ = useMe();
  const policiesQ = usePolicies();
  const siteQ = useSiteConfig();
  const me = meQ.data;
  const offered = siteQ.isError || Boolean(siteQ.data?.kyc_form);
  const required =
    offered && Boolean(policiesQ.data?.real_name_required_for_recharge) && me !== undefined && !me.managed;
  return {
    required,
    missing: required && me.kyc_status !== "verified",
    settled: !meQ.isPending && !policiesQ.isPending && !siteQ.isPending,
  };
}

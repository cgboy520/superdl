/** Users: tabs for users (-TenantsTab), organizations (-OrgsTab) and deletion requests (-DeletionsTab); the user drawer (?tenant=) and the organization drawer (?org=) are deep links; filters and search live in the URL. */

import { createFileRoute, useNavigate } from "@tanstack/react-router";
import { Card, Tabs } from "antd";
import { useTranslation } from "react-i18next";

import { deletionStatusMap } from "@superdl/ui";
import { PageContainer } from "@superdl/ui/components";

import { DeletionsTab } from "./-DeletionsTab";
import { OrgsTab } from "./-OrgsTab";
import { DRAWER_TABS, type DrawerTab } from "./-TenantDrawer";
import { TenantsTab } from "./-TenantsTab";

const USERS_TABS = ["users", "orgs", "deletions"] as const;
type UsersTabKey = (typeof USERS_TABS)[number];

export interface UsersSearch {
  /** User search: email, phone, username or id */
  q?: string;
  tab?: UsersTabKey;
  /** Tab of the open user drawer */
  dtab?: DrawerTab;
  tstatus?: "active" | "frozen";
  order?: "asc";
  dstatus?: string;
  /** User id whose drawer is open */
  tenant?: number;
  oq?: string;
  ostatus?: "active" | "dissolved";
  /** Organization uuid whose drawer is open */
  org?: string;
}

export function usersValidateSearch(search: Record<string, unknown>): UsersSearch {
  const str = (v: unknown) => (typeof v === "string" && v ? v : undefined);
  const tenant = Number(search.tenant);
  return {
    q: str(search.q),
    tab:
      USERS_TABS.includes(search.tab as UsersTabKey) && search.tab !== "users"
        ? (search.tab as UsersTabKey)
        : undefined,
    dtab:
      DRAWER_TABS.includes(search.dtab as DrawerTab) && search.dtab !== "profile"
        ? (search.dtab as DrawerTab)
        : undefined,
    tstatus: search.tstatus === "active" || search.tstatus === "frozen" ? search.tstatus : undefined,
    order: search.order === "asc" ? "asc" : undefined,
    dstatus: typeof search.dstatus === "string" && search.dstatus in deletionStatusMap ? search.dstatus : undefined,
    tenant: Number.isInteger(tenant) && tenant > 0 ? tenant : undefined,
    oq: str(search.oq),
    ostatus: search.ostatus === "active" || search.ostatus === "dissolved" ? search.ostatus : undefined,
    org: typeof search.org === "string" && /^[0-9a-f]{32}$/.test(search.org) ? search.org : undefined,
  };
}

export const Route = createFileRoute("/_app/users")({
  validateSearch: usersValidateSearch,
  component: UsersPage,
});

function UsersPage() {
  const { t } = useTranslation();
  const navigate = useNavigate({ from: "/users" });
  const tab = Route.useSearch({ select: (s) => s.tab });
  return (
    <PageContainer width="full" title={t("menu.users")}>
      <Card>
        <Tabs
          activeKey={tab ?? "users"}
          onChange={(key) =>
            void navigate({
              to: "/users",
              replace: true,
              search: (prev) => ({ ...prev, tab: key === "users" ? undefined : (key as UsersTabKey) }),
            })
          }
          items={[
            { key: "users", label: t("tenants.tabUsers"), children: <TenantsTab /> },
            { key: "orgs", label: t("orgs.tab"), children: <OrgsTab /> },
            { key: "deletions", label: t("tenants.tabDeletions"), children: <DeletionsTab /> },
          ]}
        />
      </Card>
    </PageContainer>
  );
}

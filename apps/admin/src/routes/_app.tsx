import { AlertOutlined, LogoutOutlined, MenuOutlined, QuestionCircleOutlined, SearchOutlined } from "@ant-design/icons";
import { POLL, severityMap } from "@superdl/ui";
import { adminLogoutApiAdminV1AuthLogoutPost } from "@superdl/api-client";
import { adminColors, fontSize, layout, metaOf, space, useFormat, useThemeColors } from "@superdl/ui";
import { GatedButton, LangSwitcher, StatusTag } from "@superdl/ui/components";
import { Link, Outlet, createFileRoute, redirect, useNavigate, useRouterState } from "@tanstack/react-router";
import {
  Badge,
  Button,
  Drawer,
  Dropdown,
  Grid,
  Layout,
  Menu,
  type MenuProps,
  Popover,
  Space,
  Tag,
  Typography,
  theme,
} from "antd";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import { fetchAdminMe, useAlertGroups, useAlertSummary, useSiteConfig } from "../api";
import { COMMAND_KBD_HINT, COMMAND_PALETTE_OPEN_EVENT, CommandPalette } from "../components/CommandPalette";
import { SetPassword } from "../components/SetPassword";
import { AdminQuickHelp } from "../features/help/AdminQuickHelp";
import { useAckAlertsWithFeedback, useAlertText } from "../lib/alertLink";
import { useEnvironment } from "../lib/environment";
import { MENU, MENU_GROUP_LABEL_KEY, MENU_GROUP_ORDER, ROLE_LABEL_KEY, UNTITLED_GROUPS, canSeeMenu } from "../lib/menu";
import { queryClient } from "../lib/queryClient";
import { authStore, canWriteOps, readAuthSession, useAdminRole, useAuth } from "../stores/auth";

export const Route = createFileRoute("/_app")({
  beforeLoad: async ({ location }) => {
    const session = readAuthSession();
    if (!session.accessToken) {
      throw redirect({ to: "/login", search: { returnTo: location.href } });
    }
    try {
      const me = await queryClient.query({
        queryKey: ["admin", "me"],
        queryFn: fetchAdminMe,
        staleTime: 15_000,
      });
      if (!authStore.getState().setAdmin(me, session.sessionId)) {
        throw new DOMException("Authentication session changed", "AbortError");
      }
    } catch (error) {
      const cleared = await authStore.getState().logout(session.sessionId);
      if (!cleared && readAuthSession().accessToken) throw error;
      throw redirect({ to: "/login", search: { returnTo: location.href } });
    }
  },
  component: AppRoot,
});

/** The console opens once the account has a password of its own; until then its API answers 403. */
function AppRoot() {
  const { admin } = useAuth();
  return admin?.password_change_required ? <SetPassword /> : <AppLayout />;
}

/** Open problems by rule: the badge counts what nobody has acknowledged yet. */
function AlertBell() {
  const { t } = useTranslation(["admin", "shared"]);
  const { formatAgo } = useFormat();
  const writable = canWriteOps(useAdminRole());
  const [open, setOpen] = useState(false);
  const { data: summary, isError: summaryError } = useAlertSummary({ refetchInterval: POLL.steady });
  const groupsQ = useAlertGroups({ refetchInterval: open ? POLL.steady : false });
  const text = useAlertText();
  const ack = useAckAlertsWithFeedback();
  const groups = (groupsQ.data ?? []).filter((g) => g.unacked > 0);
  const unacked = (summary?.unacked.critical ?? 0) + (summary?.unacked.warning ?? 0);
  return (
    <Popover
      trigger="click"
      placement="bottomRight"
      title={t("shell.alertsTitle")}
      open={open}
      onOpenChange={setOpen}
      content={
        <div style={{ width: 340 }}>
          <div style={{ maxHeight: 360, overflow: "auto" }}>
            {groupsQ.isError ? (
              <Space orientation="vertical" size={space.sm}>
                <Typography.Text type="secondary">{t("common.loadFailed", { ns: "shared" })}</Typography.Text>
                <Button size="small" onClick={() => void groupsQ.refetch()}>
                  {t("common.retry", { ns: "shared" })}
                </Button>
              </Space>
            ) : groups.length === 0 ? (
              <Typography.Text type="secondary">{t("shell.noAlerts")}</Typography.Text>
            ) : (
              groups.map((g) => (
                <div
                  key={g.rule}
                  style={{
                    display: "flex",
                    alignItems: "center",
                    gap: space.sm,
                    padding: "6px 0",
                    borderBottom: `1px solid ${adminColors.divider}`,
                  }}
                >
                  <StatusTag map={severityMap} value={g.severity} variant="text" icon />
                  <div style={{ flex: 1, minWidth: 0 }}>
                    <Link to="/alerts" search={{ rule: g.rule }} onClick={() => setOpen(false)}>
                      {text.groupTitle(g.rule)}
                    </Link>
                    <div style={{ color: adminColors.textSecondary, fontSize: fontSize.caption }}>
                      {t("alerts.groupLine", { count: g.open, since: formatAgo(g.first_seen_at) })}
                    </div>
                  </div>
                  <GatedButton
                    size="small"
                    reason={writable ? undefined : t("common.opsOnly")}
                    loading={ack.isPending && ack.variables.data.rule === g.rule}
                    onClick={() => ack.mutate({ data: { rule: g.rule } })}
                  >
                    {t("alerts.ack")}
                  </GatedButton>
                </div>
              ))
            )}
          </div>
          <div style={{ paddingTop: space.sm }}>
            <Link to="/alerts" onClick={() => setOpen(false)}>
              {t("shell.viewAllAlerts")}
            </Link>
          </div>
        </div>
      }
    >
      <Badge count={summaryError ? "?" : unacked} size="small" title={t("shell.alertsBadgeHint")}>
        <Button
          type="text"
          aria-label={t("shell.alertsTitle")}
          icon={<AlertOutlined style={{ fontSize: fontSize.sectionTitle, color: adminColors.alertAccent }} />}
        />
      </Badge>
    </Popover>
  );
}

/** Command palette trigger: flat in the desktop top bar, folded into the user dropdown on narrow screens */
function CommandTrigger() {
  const { t } = useTranslation();
  return (
    <Button
      type="text"
      aria-label={t("command.trigger")}
      title={t("command.trigger")}
      icon={<SearchOutlined />}
      onClick={() => window.dispatchEvent(new CustomEvent(COMMAND_PALETTE_OPEN_EVENT))}
    >
      <Typography.Text
        type="secondary"
        style={{
          fontSize: fontSize.caption,
          border: `1px solid ${adminColors.divider}`,
          borderRadius: 4,
          padding: "0 4px",
        }}
      >
        {COMMAND_KBD_HINT}
      </Typography.Text>
    </Button>
  );
}

/** localStorage key of the desktop manual-collapse state */
const SIDER_COLLAPSED_KEY = "superdl.adminSider";

const DEFAULT_SITE_NAME = "SuperDL";

/** Site name set by the operator, else the built-in one. */
function useBrand(): string {
  const { t } = useTranslation();
  const { data: site } = useSiteConfig();
  return `${site?.site_name || DEFAULT_SITE_NAME} · ${t("shell.brandSuffix")}`;
}

function Brand() {
  const brand = useBrand();
  return (
    <div
      style={{
        height: layout.topBarHeight,
        display: "flex",
        alignItems: "center",
        paddingLeft: 20,
        fontWeight: 700,
        fontSize: fontSize.sectionTitle,
        color: adminColors.dataAccent,
      }}
    >
      {brand}
    </div>
  );
}

function AppLayout() {
  const { t } = useTranslation();
  const { token } = theme.useToken();
  const colors = useThemeColors();
  const screens = Grid.useBreakpoint();
  const { admin } = useAuth();
  const navigate = useNavigate();
  const pathname = useRouterState({ select: (s) => s.location.pathname });
  const desktop = screens.lg === true;
  const [manualCollapsed, setManualCollapsed] = useState(() => localStorage.getItem(SIDER_COLLAPSED_KEY) === "1");
  const [navOpen, setNavOpen] = useState(false);
  const siderCollapsed = desktop && manualCollapsed;
  const visible = MENU.filter((m) => canSeeMenu(m.key, admin?.role ?? "readonly"));
  const selected = visible
    .map((m) => m.key)
    .filter((k) => (k === "/" ? pathname === "/" : pathname.startsWith(k)))
    .slice(-1);
  const menuItemsFor = (collapsed: boolean): NonNullable<MenuProps["items"]> =>
    MENU_GROUP_ORDER.flatMap((g) => {
      const items = visible.filter((m) => m.group === g);
      if (items.length === 0) return [];
      const children: NonNullable<MenuProps["items"]> = items.map((m) => ({
        key: m.key,
        icon: <m.icon />,
        label: (
          <Link to={m.key} aria-current={selected[0] === m.key ? "page" : undefined}>
            {t(m.labelKey)}
          </Link>
        ),
      }));
      if (UNTITLED_GROUPS.includes(g) || collapsed) return children;
      return [{ key: `group:${g}`, type: "group" as const, label: t(MENU_GROUP_LABEL_KEY[g]), children }];
    });
  const environment = useEnvironment();
  const isProd = environment === "prod";
  const brand = useBrand();

  return (
    <Layout style={{ minHeight: "100vh" }}>
      <a href="#main" className="skip-link">
        {t("shell.skipToMain")}
      </a>
      {desktop ? (
        <Layout.Sider
          width={layout.siderWidth}
          collapsedWidth={layout.siderCollapsedWidth}
          collapsible
          collapsed={siderCollapsed}
          onCollapse={(v, type) => {
            if (type === "clickTrigger") {
              setManualCollapsed(v);
              localStorage.setItem(SIDER_COLLAPSED_KEY, v ? "1" : "0");
            }
          }}
          style={{ background: token.colorBgContainer }}
        >
          <Brand />
          <nav aria-label={t("shell.primaryNav")}>
            <Menu
              mode="inline"
              selectedKeys={selected}
              items={menuItemsFor(siderCollapsed)}
              style={{ borderRight: 0 }}
              onClick={({ key }) => {
                if (siderCollapsed && typeof key === "string" && key.startsWith("/")) {
                  void navigate({ to: key });
                }
              }}
            />
          </nav>
        </Layout.Sider>
      ) : (
        <Drawer
          placement="left"
          size={layout.navDrawerWidth}
          open={navOpen}
          onClose={() => setNavOpen(false)}
          title={brand}
          styles={{ body: { padding: 0 } }}
        >
          <nav aria-label={t("shell.primaryNav")}>
            <Menu
              mode="inline"
              selectedKeys={selected}
              items={menuItemsFor(false)}
              style={{ borderRight: 0 }}
              onClick={() => setNavOpen(false)}
            />
          </nav>
        </Drawer>
      )}
      <Layout>
        <Layout.Header
          style={{
            position: "sticky",
            top: 0,
            zIndex: 100,
            background: token.colorBgContainer,
            borderTop: isProd ? `3px solid ${colors.negative}` : undefined,
            borderBottom: `1px solid ${adminColors.divider}`,
            display: "flex",
            alignItems: "center",
            justifyContent: "space-between",
            paddingInline: 24,
            height: layout.topBarHeight,
            lineHeight: `${layout.topBarHeight}px`,
          }}
        >
          <Space size={space.md}>
            {!desktop && (
              <Button
                type="text"
                aria-label={t("shell.openMenu")}
                icon={<MenuOutlined />}
                onClick={() => setNavOpen(true)}
              />
            )}
            {environment && (
              <Tag color={isProd ? "red" : "cyan"}>{isProd ? t("shell.envProd") : t("shell.envDev")}</Tag>
            )}
          </Space>
          <Space size={space.xl}>
            {screens.md && (
              <>
                <CommandTrigger />
                <LangSwitcher />
                <AlertBell />
              </>
            )}
            <Dropdown
              menu={{
                items: [
                  {
                    key: "help",
                    icon: <QuestionCircleOutlined />,
                    label: <Link to="/help">{t("shell.helpCentre")}</Link>,
                  },
                  {
                    key: "logout",
                    icon: <LogoutOutlined />,
                    label: t("shell.logout"),
                    onClick: () => {
                      void (async () => {
                        const { sessionId } = readAuthSession();
                        // Keep the request outside the lock; its 401 handler may acquire it.
                        try {
                          await adminLogoutApiAdminV1AuthLogoutPost();
                        } catch {
                          /* ignored */
                        }
                        const cleared = await authStore.getState().logout(sessionId);
                        if (cleared || !readAuthSession().accessToken) await navigate({ to: "/login" });
                      })();
                    },
                  },
                ],
              }}
              {...(screens.md
                ? {}
                : {
                    popupRender: (menu) => (
                      <div
                        style={{
                          background: token.colorBgElevated,
                          borderRadius: token.borderRadiusLG,
                          boxShadow: token.boxShadowSecondary,
                          overflow: "hidden",
                        }}
                      >
                        <div
                          style={{
                            display: "flex",
                            alignItems: "center",
                            gap: 12,
                            padding: "8px 12px",
                            borderBottom: `1px solid ${adminColors.divider}`,
                          }}
                        >
                          <CommandTrigger />
                          <LangSwitcher />
                          <AlertBell />
                        </div>
                        {menu}
                      </div>
                    ),
                  })}
            >
              <Space style={{ cursor: "pointer" }}>
                <Typography.Text>{admin?.username ?? "-"}</Typography.Text>
                <Tag>
                  {(() => {
                    const roleKey = metaOf(ROLE_LABEL_KEY, admin?.role ?? "");
                    return roleKey ? t(roleKey) : admin?.role;
                  })()}
                </Tag>
              </Space>
            </Dropdown>
          </Space>
        </Layout.Header>
        <Layout.Content id="main" tabIndex={-1} style={{ padding: 24, outline: "none" }}>
          <Outlet />
        </Layout.Content>
        <CommandPalette />
        <AdminQuickHelp />
      </Layout>
    </Layout>
  );
}

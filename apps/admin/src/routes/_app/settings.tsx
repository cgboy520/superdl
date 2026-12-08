/** Settings: grouped navigation on the left, one section on the right (`?s=<section>`); a role sees the sections it reads. */

import { createFileRoute, useNavigate } from "@tanstack/react-router";
import { Grid, Menu, Space, Tooltip, Typography } from "antd";
import { useTranslation } from "react-i18next";

import { adminColors, fontSize, space } from "@superdl/ui";
import { PageContainer } from "@superdl/ui/components";

import { useDeployment } from "../../api";
import { HelpLink } from "../../components/HelpLink";
import { isSettingsSection, type SettingsSection } from "../../lib/links";
import { useAdminRole } from "../../stores/auth";
import { AdminsSection } from "./-settingsAdmins";
import { AnnouncementsSection } from "./-settingsAnnouncements";
import { ConfigSection, type ConfigState, sectionDirty, sectionLevel, useConfigState } from "./-settingsConfig";
import { useSettingsCopy } from "./-settingsFields";
import { LegalDocsSection } from "./-settingsLegal";
import { groupsForRole, isConfigSection, resolveSection, SECTION_KIND } from "./-settingsModel";
import { PoliciesSection } from "./-settingsPolicies";

export const Route = createFileRoute("/_app/settings")({
  validateSearch: (search: Record<string, unknown>): { s?: SettingsSection } => ({
    s: isSettingsSection(search.s) ? search.s : undefined,
  }),
  component: SettingsPage,
});

const DOT_COLOR = { error: adminColors.negative, warning: adminColors.alertAccent } as const;

/** Navigation entry: the section name, a dot while something is unfinished, a mark while edits are unsaved. */
function NavLabel({ section, config }: { section: SettingsSection; config: ConfigState }) {
  const { t } = useTranslation();
  const level = isConfigSection(section) ? sectionLevel(section, config) : null;
  const dirty = isConfigSection(section) && sectionDirty(section, config);
  return (
    <Space size={space.sm}>
      {t(`settings.section.${section}`)}
      {level && (
        <Tooltip title={t("settings.incomplete")}>
          <span
            role="img"
            aria-label={t("settings.incomplete")}
            style={{ display: "inline-block", width: 8, height: 8, borderRadius: 4, background: DOT_COLOR[level] }}
          />
        </Tooltip>
      )}
      {dirty && (
        <Tooltip title={t("settings.unsaved")}>
          <span role="img" aria-label={t("settings.unsaved")} style={{ color: adminColors.alertAccent }}>
            *
          </span>
        </Tooltip>
      )}
    </Space>
  );
}

/** Currency, billing time zone and compliance rules of the deployment: set at install, shown read-only. */
function DeploymentIdentity() {
  const { t } = useTranslation();
  const copy = useSettingsCopy();
  const { data } = useDeployment();
  if (!data) return null;
  const rows: [string, string][] = [
    [t("settings.identity.currency"), data.currency],
    [t("settings.identity.timezone"), data.billing_timezone],
    [t("settings.identity.profile"), copy.profile(data.compliance_profile)],
  ];
  return (
    <Space
      orientation="vertical"
      size={space.xs}
      style={{ padding: `${space.md}px ${space.lg}px`, fontSize: fontSize.caption }}
    >
      <Typography.Text strong style={{ fontSize: fontSize.caption }}>
        {t("settings.identity.title")}
      </Typography.Text>
      {rows.map(([label, value]) => (
        <span key={label}>
          <Typography.Text type="secondary" style={{ fontSize: fontSize.caption }}>
            {label}
          </Typography.Text>{" "}
          {value}
        </span>
      ))}
      <HelpLink topic="settings.identity">{t("settings.identity.help")}</HelpLink>
    </Space>
  );
}

function SectionBody({
  section,
  config,
  onGo,
}: {
  section: SettingsSection;
  config: ConfigState;
  onGo: (section: SettingsSection) => void;
}) {
  switch (SECTION_KIND[section]) {
    case "policies":
      return <PoliciesSection />;
    case "announcements":
      return <AnnouncementsSection />;
    case "legal":
      return <LegalDocsSection />;
    case "admins":
      return <AdminsSection />;
    case "config":
      return <ConfigSection key={section} section={section} config={config} onGo={onGo} />;
  }
}

function SettingsPage() {
  const { t } = useTranslation();
  const role = useAdminRole();
  const screens = Grid.useBreakpoint();
  const navigate = useNavigate();
  const section = resolveSection(Route.useSearch({ select: (s) => s.s }), role);
  const config = useConfigState(role === "admin");
  const go = (next: SettingsSection) => void navigate({ to: "/settings", replace: true, search: { s: next } });
  const menuItems = groupsForRole(role).map((g) => ({
    type: "group" as const,
    key: g.group,
    label: t(`settings.group.${g.group}`),
    children: g.sections.map((s) => ({ key: s, label: <NavLabel section={s} config={config} /> })),
  }));
  return (
    <PageContainer title={t("menu.settings")}>
      <div
        style={{
          display: "flex",
          gap: space.xl,
          alignItems: "flex-start",
          flexDirection: screens.lg ? "row" : "column",
        }}
      >
        <div style={{ width: screens.lg ? 200 : "100%", flex: "none" }}>
          <Menu
            mode={screens.lg ? "inline" : "horizontal"}
            selectedKeys={[section]}
            items={menuItems}
            onClick={(e) => {
              if (isSettingsSection(e.key)) go(e.key);
            }}
            style={{ width: "100%", background: "transparent", borderInlineEnd: "none" }}
          />
          <DeploymentIdentity />
        </div>
        <div style={{ flex: 1, minWidth: 0, width: "100%" }}>
          <SectionBody section={section} config={config} onGo={go} />
        </div>
      </div>
    </PageContainer>
  );
}

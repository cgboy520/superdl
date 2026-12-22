/** Three-step start guide: register and top up (verifying in between where the deployment asks for it), pick a spec, connect over SSH. */

import { brand, fontFamilyMono, fontSize, fontWeight, layout, space, textOnAccent } from "@superdl/ui";
import { Link } from "@tanstack/react-router";
import { theme, Typography } from "antd";
import type { ReactNode } from "react";
import { useTranslation } from "react-i18next";

import { usePolicies, useSiteConfig } from "../../api/queries";
import { useIsLoggedIn } from "../../stores/auth";
import { LandingSection } from "./LandingSection";

function StepCard({ n, title, children }: { n: number; title: string; children?: ReactNode }) {
  const { token } = theme.useToken();
  return (
    <div style={{ display: "flex", flexDirection: "column", gap: space.sm }}>
      <span
        style={{
          fontFamily: fontFamilyMono,
          fontSize: fontSize.kpi,
          fontWeight: fontWeight.semibold,
          lineHeight: 1,
          color: token.colorTextQuaternary,
        }}
      >
        {n}
      </span>
      <Typography.Text style={{ fontWeight: fontWeight.semibold, fontSize: fontSize.sectionTitle }}>
        {title}
      </Typography.Text>
      {children}
    </div>
  );
}

export function QuickStartSection() {
  const { t } = useTranslation();
  const loggedIn = useIsLoggedIn();
  const { data: site } = useSiteConfig();
  const { data: policies } = usePolicies();
  const verifies = Boolean(site?.kyc_form) && Boolean(policies?.real_name_required_for_recharge);

  return (
    <LandingSection id="quickstart" title={t("landing.quickStart.title")}>
      <div
        style={{
          display: "grid",
          gridTemplateColumns: "repeat(auto-fit, minmax(260px, 1fr))",
          gap: layout.cardGap,
          alignItems: "start",
        }}
      >
        <StepCard n={1} title={verifies ? t("landing.quickStart.step1Verify") : t("landing.quickStart.step1")}>
          <Link to={loggedIn ? "/billing" : "/login"} search={loggedIn ? {} : { mode: "register" }}>
            {loggedIn ? t("landing.quickStart.step1LinkIn") : t("landing.quickStart.step1Link")}
          </Link>
        </StepCard>
        <StepCard n={2} title={t("landing.quickStart.step2")}>
          <Link to="/market">{t("landing.quickStart.step2Link")}</Link>
        </StepCard>
        <StepCard n={3} title={t("landing.quickStart.step3")}>
          <div
            style={{
              background: brand.ink,
              border: `1px solid ${brand.inkBorder}`,
              borderRadius: layout.cardRadius,
              padding: `${space.md}px ${space.lg}px`,
              fontFamily: fontFamilyMono,
              color: textOnAccent,
              overflowX: "auto",
            }}
          >
            <span style={{ color: brand.inkTextMuted, userSelect: "none" }}>$ </span>
            {t("landing.quickStart.command")}
          </div>
        </StepCard>
      </div>
    </LandingSection>
  );
}

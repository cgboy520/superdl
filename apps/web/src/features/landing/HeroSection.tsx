/** Home Hero: title (site name), slogan and one call to action. */

import { brand, brandInverseButtonStyle, fontSize, fontWeight, layout, space } from "@superdl/ui";
import { Link } from "@tanstack/react-router";
import { Button, Grid, Typography } from "antd";
import { useTranslation } from "react-i18next";

import { GRID_TEXTURE } from "../../components/gridTexture";
import { useSiteBrand } from "../../lib/brand";
import { useIsLoggedIn } from "../../stores/auth";

export function HeroSection() {
  const { t } = useTranslation();
  const loggedIn = useIsLoggedIn();
  const { name, slogan } = useSiteBrand();
  const wide = Grid.useBreakpoint().lg;

  return (
    <section
      style={{
        backgroundImage: `${GRID_TEXTURE}, ${brand.heroBg}`,
        padding: `${wide ? space.xxl * 2 : space.xxl}px ${layout.contentPadding}px`,
        textAlign: "center",
      }}
    >
      <div style={{ maxWidth: 720, margin: "0 auto" }}>
        <Typography.Title
          style={{
            color: brand.onHero,
            fontSize: wide ? fontSize.display : fontSize.kpi,
            fontWeight: fontWeight.semibold,
            lineHeight: 1.2,
            marginTop: 0,
            marginBottom: space.md,
          }}
        >
          {t("landing.hero.title", { name })}
        </Typography.Title>
        <Typography.Paragraph
          style={{
            color: brand.onHeroMuted,
            fontSize: wide ? fontSize.pageTitle : fontSize.sectionTitle,
            marginBottom: space.xl,
          }}
        >
          {slogan ?? t("landing.hero.subtitle")}
        </Typography.Paragraph>
        <Link to={loggedIn ? "/instances" : "/login"} search={loggedIn ? {} : { mode: "register" }}>
          <Button size="large" style={{ ...brandInverseButtonStyle, paddingInline: space.xxl }}>
            {loggedIn ? t("common.enterConsole") : t("landing.hero.ctaPrimary")}
          </Button>
        </Link>
      </div>
    </section>
  );
}

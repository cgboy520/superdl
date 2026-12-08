/** Public home: hero, the price list and the start guide. */

import { createFileRoute } from "@tanstack/react-router";
import { theme } from "antd";

import { AppTopBar } from "../components/layout/AppTopBar";
import { SiteFooter } from "../components/layout/SiteFooter";
import { HeroSection } from "../features/landing/HeroSection";
import { PricingSection } from "../features/landing/PricingSection";
import { QuickStartSection } from "../features/landing/QuickStartSection";
import { useHashScroll } from "../lib/useHashScroll";

export const Route = createFileRoute("/")({
  component: LandingPage,
});

function LandingPage() {
  useHashScroll();
  const { token } = theme.useToken();
  return (
    <div style={{ minHeight: "100vh", background: token.colorBgLayout }}>
      <AppTopBar variant="public" />
      <main id="main">
        <HeroSection />
        <PricingSection />
        <QuickStartSection />
      </main>
      <SiteFooter />
    </div>
  );
}

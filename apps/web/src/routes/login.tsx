/** Sign-in page: account sign-in (phone or email, by code or password), tenant member sign-in,
 *  sign-up and password recovery; the brand column carries the slogan and one live price line. */

import type { SkuMarketOut, TokenPairOut } from "@superdl/api-client";
import { brand, compareAmounts, fontSize, space, useFormat } from "@superdl/ui";
import { LangSwitcher } from "@superdl/ui/components";
import { createFileRoute, Link, useNavigate, useRouter } from "@tanstack/react-router";
import { App, Button, Divider, Grid, Space, theme, Typography } from "antd";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import { useSkus } from "../api/queries";
import { GRID_TEXTURE } from "../components/gridTexture";
import { ThemeToggle } from "../components/layout/AppTopBar";
import { BrandLogo } from "../components/layout/BrandLogo";
import { isTenantCode } from "../features/auth/handles";
import { LoginForm } from "../features/auth/LoginForm";
import { MemberLoginForm } from "../features/auth/MemberLoginForm";
import { RegisterForm } from "../features/auth/RegisterForm";
import { ResetForm } from "../features/auth/ResetForm";
import { useSiteBrand } from "../lib/brand";
import { dedupAvailableTotal } from "../lib/inventory";
import { authStore } from "../stores/auth";

interface LoginSearch {
  redirect?: string;
  mode?: "register";
  /** Tenant code of a member sign-in link: opens the member form with the code filled in. */
  tenant?: string;
}

export const Route = createFileRoute("/login")({
  validateSearch: (search: Record<string, unknown>): LoginSearch => {
    const out: LoginSearch = {};
    const r = search.redirect;
    if (typeof r === "string" && r !== "") {
      try {
        const u = new URL(r, window.location.origin);
        if (u.origin === window.location.origin && !u.pathname.startsWith("//")) {
          out.redirect = `${u.pathname}${u.search}${u.hash}`;
        }
      } catch {
        /* ignored */
      }
    }
    if (search.mode === "register") out.mode = "register";
    if (typeof search.tenant === "string" && isTenantCode(search.tenant)) out.tenant = search.tenant.toLowerCase();
    return out;
  },
  component: LoginPage,
});

type View = "login" | "member" | "register" | "reset";

/** Lowest per-card hourly price among GPU specs (amount-string comparison, no float); null without GPU specs on sale. */
function minGpuHourlyPrice(skus: readonly SkuMarketOut[]): string | null {
  let min: string | null = null;
  for (const s of skus) {
    if (!s.gpu_model) continue;
    if (min === null || compareAmounts(s.price_hourly, min) < 0) min = s.price_hourly;
  }
  return min;
}

/** Left brand column (lg+): the site slogan and, once /skus answers, one line with the lowest GPU hourly price and the stock. */
function BrandPane() {
  const { t } = useTranslation();
  const { slogan } = useSiteBrand();
  const { formatHourlyPrice } = useFormat();
  const { data: skus } = useSkus();
  const minPrice = minGpuHourlyPrice(skus ?? []);
  return (
    <div
      style={{
        width: "45%",
        backgroundImage: `${GRID_TEXTURE}, ${brand.heroBg}`,
        display: "flex",
        flexDirection: "column",
        padding: 40,
      }}
    >
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
        <Link to="/" style={{ textDecoration: "none" }}>
          <BrandLogo variant="light" />
        </Link>
        <Link to="/" className="topbar-link">
          {t("login.backHome")}
        </Link>
      </div>
      <div style={{ flex: 1, display: "flex", flexDirection: "column", justifyContent: "center" }}>
        <Typography.Title style={{ color: brand.onHero, fontSize: fontSize.kpi, marginBottom: space.lg }}>
          {slogan ?? t("login.slogan")}
        </Typography.Title>
        {minPrice !== null && (
          <span style={{ color: "rgba(255,255,255,0.9)", fontSize: fontSize.sectionTitle }}>
            {t("login.liveLine", { price: formatHourlyPrice(minPrice), n: dedupAvailableTotal(skus ?? []) })}
          </span>
        )}
      </div>
    </div>
  );
}

function LoginPage() {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const router = useRouter();
  const { redirect: redirectTo, mode: searchMode, tenant } = Route.useSearch();
  const { message } = App.useApp();
  const screens = Grid.useBreakpoint();
  const { token } = theme.useToken();
  const { name: brandName } = useSiteBrand();
  const [view, setView] = useState<View>(tenant ? "member" : searchMode === "register" ? "register" : "login");

  const onLoggedIn = async (pair: TokenPairOut) => {
    await authStore.getState().login(pair.access_token);
    if (redirectTo) {
      router.history.push(redirectTo);
    } else {
      await navigate({ to: "/instances" });
    }
  };
  const loggedIn = (pair: TokenPairOut) => void onLoggedIn(pair);
  const linkTo = (next: View, label: string) => (
    <Button type="link" size="small" style={{ paddingInline: 0 }} onClick={() => setView(next)}>
      {label}
    </Button>
  );

  const title = {
    login: t("login.title", { name: brandName }),
    member: t("login.memberLogin"),
    register: t("login.registerTitle", { name: brandName }),
    reset: t("login.resetTitle"),
  }[view];

  return (
    <div style={{ minHeight: "100vh", display: "flex" }}>
      {screens.lg && <BrandPane />}
      <div
        style={{
          flex: 1,
          background: token.colorBgContainer,
          display: "flex",
          alignItems: "center",
          justifyContent: "center",
          padding: 24,
          position: "relative",
        }}
      >
        <div style={{ position: "absolute", top: 16, right: 16 }}>
          <Space size={space.xs}>
            <ThemeToggle variant="plain" />
            <LangSwitcher variant="light" />
          </Space>
        </div>
        <div style={{ width: "100%", maxWidth: 380 }}>
          {!screens.lg && (
            <div style={{ marginBottom: 24 }}>
              <Link to="/" style={{ textDecoration: "none" }}>
                <BrandLogo />
              </Link>
            </div>
          )}
          <Typography.Title level={3} style={{ marginTop: 0, marginBottom: space.xl }}>
            {title}
          </Typography.Title>
          {view === "login" && (
            <>
              <LoginForm onLoggedIn={loggedIn} onForgot={() => setView("reset")} />
              <div style={{ marginTop: space.md }}>
                <Typography.Text type="secondary">{t("login.noAccount")} </Typography.Text>
                {linkTo("register", t("login.goRegister"))}
              </div>
              <Divider plain style={{ marginBlock: space.lg }}>
                <Typography.Text type="secondary">{t("login.or")}</Typography.Text>
              </Divider>
              <Button block size="large" onClick={() => setView("member")}>
                {t("login.memberLogin")}
              </Button>
            </>
          )}
          {view === "member" && (
            <>
              <MemberLoginForm tenantCode={tenant} onLoggedIn={loggedIn} />
              <div style={{ marginTop: space.md }}>{linkTo("login", t("login.backToAccountLogin"))}</div>
            </>
          )}
          {view === "register" && (
            <>
              <RegisterForm onLoggedIn={loggedIn} />
              <div style={{ marginTop: space.md }}>
                <Typography.Text type="secondary">{t("login.hasAccount")} </Typography.Text>
                {linkTo("login", t("login.goLogin"))}
              </div>
            </>
          )}
          {view === "reset" && (
            <>
              <ResetForm
                onLoggedIn={(pair) => {
                  loggedIn(pair);
                  message.success(t("login.resetDone"));
                }}
              />
              <div style={{ marginTop: space.md }}>{linkTo("login", t("login.backToLogin"))}</div>
            </>
          )}
        </div>
      </div>
    </div>
  );
}

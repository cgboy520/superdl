import { adminThemeComponents, adminThemeToken, CurrencyProvider, ThemeProvider } from "@superdl/ui";
import { NotFoundView, RouteErrorFallbackView } from "@superdl/ui/components";
import { createRootRoute, Outlet, type ErrorComponentProps } from "@tanstack/react-router";
import { App as AntApp, ConfigProvider, theme } from "antd";
import { useEffect, type ReactNode } from "react";
import { useTranslation } from "react-i18next";

import { useAppLocale } from "@superdl/ui";
import { useDeployment } from "../api";
import { useSiteName } from "../lib/brand";
import { useAuth } from "../stores/auth";

export const Route = createRootRoute({
  component: RootLayout,
  errorComponent: RouteErrorFallback,
  notFoundComponent: NotFoundPage,
});

/** Theme + locale + deployment currency (`GET /deployment`, readable by every role, only once signed in). */
function DarkShell({ children }: { children: ReactNode }) {
  const antdLocale = useAppLocale();
  const { t } = useTranslation();
  const siteName = useSiteName();
  useEffect(() => {
    if (siteName) document.title = t("app.title", { name: siteName });
  }, [t, siteName]);
  const { accessToken } = useAuth();
  const { data: deployment } = useDeployment({ enabled: accessToken != null });
  return (
    <ConfigProvider
      locale={antdLocale}
      theme={{
        algorithm: theme.darkAlgorithm,
        token: adminThemeToken,
        components: adminThemeComponents,
      }}
    >
      <ThemeProvider value="admin">
        <CurrencyProvider currency={deployment?.currency ?? null}>{children}</CurrencyProvider>
      </ThemeProvider>
    </ConfigProvider>
  );
}

function RootLayout() {
  return (
    <DarkShell>
      <AntApp>
        <Outlet />
      </AntApp>
    </DarkShell>
  );
}

/** Global error boundary (RouteErrorFallbackView shared with web). */
function RouteErrorFallback({ error, reset }: ErrorComponentProps) {
  const { t } = useTranslation();
  return (
    <DarkShell>
      <RouteErrorFallbackView error={error} reset={reset} homeLabel={t("common.backOverview")} />
    </DarkShell>
  );
}

function NotFoundPage() {
  const { t } = useTranslation();
  return (
    <DarkShell>
      <NotFoundView homeTo="/" homeLabel={t("common.backOverview")} />
    </DarkShell>
  );
}

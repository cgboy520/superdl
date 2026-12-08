/** Service endpoint card: access URL and auth mode, plus one banner when the service is unready, frozen or failed. */

import type { ServiceOut } from "@superdl/api-client";
import { space, TEST_IDS } from "@superdl/ui";
import { CopyButton, GatedButton } from "@superdl/ui/components";
import { Link } from "@tanstack/react-router";
import { Alert, Button, Card, Space, Typography } from "antd";
import type { ReactNode } from "react";
import { useTranslation } from "react-i18next";

interface Banner {
  type: "warning" | "error";
  title: string;
  action: ReactNode;
}

export function EndpointCard({
  service,
  onShowLogs,
  onShowEvents,
}: {
  service: ServiceOut;
  onShowLogs: () => void;
  onShowEvents: () => void;
}) {
  const { t } = useTranslation();
  const live = service.status === "running" || service.status === "unready";
  const logsButton = (
    <Button size="small" onClick={onShowLogs}>
      {t("services.detail.checkLogs")}
    </Button>
  );
  const banners: Record<string, Banner> = {
    unready: { type: "warning", title: t("services.detail.unreadyHint"), action: logsButton },
    frozen: {
      type: "error",
      title: t("services.detail.frozenHint"),
      action: (
        <Link to="/billing">
          <Button size="small" type="primary" danger>
            {t("attention.goRecharge")}
          </Button>
        </Link>
      ),
    },
    failed: {
      type: "error",
      title: t("services.detail.failedHint"),
      action: (
        <Space size={space.sm}>
          {logsButton}
          <Button size="small" onClick={onShowEvents}>
            {t("attention.viewEvents")}
          </Button>
        </Space>
      ),
    },
  };
  const banner = banners[service.status];
  return (
    <Card size="small" title={t("services.detail.endpointCard")}>
      <Space orientation="vertical" size={space.sm} style={{ width: "100%" }}>
        <div style={{ display: "flex", flexWrap: "wrap", alignItems: "center", gap: space.sm }}>
          <Typography.Text code className="mono" style={{ wordBreak: "break-all" }} data-testid={TEST_IDS.endpointUrl}>
            {service.url}
          </Typography.Text>
          <Space size={space.sm}>
            <CopyButton text={service.url} label={t("services.copyEndpoint")} ariaLabel={t("services.copyEndpoint")} />
            <GatedButton
              size="small"
              reason={live ? undefined : t("services.endpointUnreachable")}
              onClick={() => window.open(service.url, "_blank", "noopener,noreferrer")}
            >
              {t("services.openEndpoint")}
            </GatedButton>
          </Space>
        </div>
        <Typography.Text type="secondary">
          {service.require_api_key ? t("services.authRequired") : t("services.authPublic")}
        </Typography.Text>
        {banner && <Alert type={banner.type} showIcon title={banner.title} action={banner.action} />}
      </Space>
    </Card>
  );
}

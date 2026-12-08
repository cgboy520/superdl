/** Support contact from the site configuration; renders nothing when no channel is configured. */

import { space } from "@superdl/ui";
import { CopyButton } from "@superdl/ui/components";
import { Space, Typography } from "antd";
import { useTranslation } from "react-i18next";

import { useSiteConfig } from "../../api/queries";

export function SupportContact() {
  const { t } = useTranslation();
  const { data: site } = useSiteConfig();
  const email = site?.support_email;
  const wechat = site?.support_wechat;
  if (!email && !wechat) return null;
  return (
    <Space size={[space.lg, space.xs]} wrap>
      <Typography.Text type="secondary">{t("support.contactTitle")}</Typography.Text>
      {wechat && (
        <Space size={space.xs}>
          <Typography.Text>{t("support.contactWechat")}</Typography.Text>
          <Typography.Text code>{wechat}</Typography.Text>
          <CopyButton text={wechat} />
        </Space>
      )}
      {email && (
        <Space size={space.xs}>
          <Typography.Text>{t("support.contactEmail")}</Typography.Text>
          <a href={`mailto:${email}`}>{email}</a>
        </Space>
      )}
    </Space>
  );
}

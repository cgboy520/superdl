/** What the account is verified as: the holder's name, the ID number as stored (masked) and when. */

import type { KycStatusOut } from "@superdl/api-client";
import { formatDateTime, space } from "@superdl/ui";
import { KeyValue } from "@superdl/ui/components";
import { Space, Tag } from "antd";
import { useTranslation } from "react-i18next";

import { ContinueButton } from "../../components/Detour";

export function VerifiedIdentity({ status, next }: { status: KycStatusOut; next: string | undefined }) {
  const { t } = useTranslation();
  return (
    <Space orientation="vertical" size={space.lg} style={{ width: "100%" }}>
      <KeyValue
        labelWidth={96}
        items={[
          { label: t("settings.kycStatusLabel"), value: <Tag color="green">{t("settings.verified")}</Tag> },
          { label: t("settings.kycNameLabel"), value: status.full_name },
          { label: t("settings.kycNumberLabel"), value: status.identity_masked, mono: true },
          {
            label: t("settings.kycVerifiedAtLabel"),
            value: status.verified_at ? formatDateTime(status.verified_at) : null,
          },
        ]}
      />
      {next && <ContinueButton to={next} />}
    </Space>
  );
}

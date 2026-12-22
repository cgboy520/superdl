/** What the account is verified as: the holder's name, the ID number as stored (masked) and when. */

import type { KycStatusOut } from "@superdl/api-client";
import { formatDateTime } from "@superdl/ui";
import { KeyValue } from "@superdl/ui/components";
import { Tag } from "antd";
import { useTranslation } from "react-i18next";

export function VerifiedIdentity({ status }: { status: KycStatusOut }) {
  const { t } = useTranslation();
  return (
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
  );
}

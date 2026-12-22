/** The way to the first instance: verify (where the deployment asks for it) → top up → pick a spec
 *  and start. One button leads to the first step still open; each step ends with the way to the next. */

import { Link } from "@tanstack/react-router";
import { compareAmounts, space } from "@superdl/ui";
import { Button, Skeleton, Steps, Typography } from "antd";
import { useTranslation } from "react-i18next";

import { useWallet } from "../api/queries";
import { useRealName } from "../lib/useRealName";

const TOP_UP_THEN_MARKET = "/billing?next=%2Fmarket";

export function OnboardingSteps() {
  const { t } = useTranslation();
  const walletQ = useWallet();
  const realName = useRealName();
  if (!realName.settled || walletQ.isPending) {
    return <Skeleton active paragraph={{ rows: 2 }} style={{ maxWidth: 560 }} />;
  }
  const funded = walletQ.data !== undefined && compareAmounts(walletQ.data.balance, "0") > 0;
  const titles = [
    ...(realName.required ? [t("onboarding.verify")] : []),
    t("onboarding.topUp"),
    t("onboarding.create"),
  ];
  const lastStep = titles.length - 1;
  const current = realName.missing ? 0 : funded ? lastStep : lastStep - 1;
  return (
    <div
      style={{
        display: "flex",
        flexDirection: "column",
        alignItems: "center",
        gap: space.xl,
        width: "100%",
        maxWidth: 560,
      }}
    >
      <Typography.Text strong>{t("onboarding.title")}</Typography.Text>
      <Steps
        size="small"
        responsive={false}
        titlePlacement="vertical"
        current={current}
        style={{ width: "100%" }}
        items={titles.map((title) => ({ title }))}
      />
      {realName.missing ? (
        <Link to="/settings" search={{ tab: "realname", next: TOP_UP_THEN_MARKET }}>
          <Button type="primary">{t("detour.goVerify")}</Button>
        </Link>
      ) : !funded ? (
        <Link to="/billing" search={{ next: "/market" }}>
          <Button type="primary">{t("attention.goRecharge")}</Button>
        </Link>
      ) : (
        <Link to="/market">
          <Button type="primary">{t("instances.goMarket")}</Button>
        </Link>
      )}
    </div>
  );
}

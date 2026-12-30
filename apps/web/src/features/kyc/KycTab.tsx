/** Identity verification tab of account settings (shown only when the compliance profile offers a
 *  KYC form): skeleton / error with retry / the verified identity / one line when not offered /
 *  the verification itself. */

import type { UserOut } from "@superdl/api-client";
import { POLL } from "@superdl/ui";
import { DataErrorAlert } from "@superdl/ui/components";
import { useQueryClient } from "@tanstack/react-query";
import { App, Card, Skeleton, Typography } from "antd";
import { useEffect, useRef } from "react";
import { useTranslation } from "react-i18next";

import { keys } from "../../api/keys";
import { useKycStatus } from "../../api/queries";
import { KycFlow } from "./KycFlow";
import { forgetQrAttempt } from "./qrAttempt";
import { VerifiedIdentity } from "./VerifiedIdentity";

const isWaiting = (state: string | undefined) => state === "scan" || state === "face";

export function KycTab({
  me,
  enabled,
  phoneRequired,
  loading,
  error,
  onRetry,
  next,
}: {
  me: UserOut | undefined;
  enabled: boolean;
  /** The deployment requires a phone on every account */
  phoneRequired: boolean;
  loading: boolean;
  error: boolean;
  onRetry: () => void;
  /** Offered once verified: the page that asked for it */
  next?: string | undefined;
}) {
  const { t } = useTranslation();
  const { message } = App.useApp();
  const queryClient = useQueryClient();
  const statusQ = useKycStatus({
    enabled: me !== undefined,
    staleTime: 0,
    refetchInterval: (q) => (isWaiting(q.state.data?.state) ? POLL.payment : false),
  });
  const status = statusQ.data;
  const state = status?.state;
  const lastState = useRef<string | undefined>(undefined);
  const accountStale = state === "verified" && me !== undefined && me.kyc_status !== "verified";

  useEffect(() => {
    const waited = isWaiting(lastState.current);
    lastState.current = state;
    if (state === "verified" || state === "failed") forgetQrAttempt();
    if (state === "verified" && waited) message.success(t("settings.realNameDone"));
  }, [state, message, t]);

  useEffect(() => {
    if (accountStale) void queryClient.invalidateQueries({ queryKey: keys.me });
  }, [accountStale, queryClient]);

  return (
    <Card>
      {error || (statusQ.isError && !status) ? (
        <DataErrorAlert
          onRetry={() => {
            onRetry();
            void statusQ.refetch();
          }}
        />
      ) : loading || !me || !status ? (
        <Skeleton active paragraph={{ rows: 2 }} title={false} />
      ) : status.state === "verified" ? (
        <VerifiedIdentity status={status} next={next} />
      ) : !enabled ? (
        <Typography.Text type="secondary">{t("settings.realNameDisabled")}</Typography.Text>
      ) : (
        <KycFlow key={me.id} userId={me.id} needsPhone={phoneRequired && !me.phone} status={status} next={next} />
      )}
    </Card>
  );
}

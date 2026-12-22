/** Links into and out of a detour: top up or verify, then come back to the page that asked for it. */

import { Link, useRouter } from "@tanstack/react-router";
import { Alert, Button, type ButtonProps } from "antd";
import type { ReactNode } from "react";
import { useTranslation } from "react-i18next";

import { continueLabelKey } from "../lib/returnTo";
import { useHere } from "../lib/useHere";
import { useRealName } from "../lib/useRealName";

/** To the top-up form; after the payment it offers the way back to this page. */
export function TopUpLink({ children }: { children: ReactNode }) {
  const here = useHere();
  return (
    <Link to="/billing" search={{ next: here }}>
      {children}
    </Link>
  );
}

/** Shown where an unverified account would be refused; nothing otherwise. */
export function RealNameNotice() {
  const { t } = useTranslation();
  const here = useHere();
  const { missing } = useRealName();
  if (!missing) return null;
  return (
    <Alert
      type="warning"
      showIcon
      title={t("detour.realNameNeeded")}
      action={
        <Link to="/settings" search={{ tab: "realname", next: here }}>
          <Button size="small">{t("detour.goVerify")}</Button>
        </Link>
      }
    />
  );
}

/** The way back, named after what waits there. */
export function ContinueButton({ to, onClick, ...rest }: { to: string } & Omit<ButtonProps, "children">) {
  const { t } = useTranslation();
  const router = useRouter();
  return (
    <Button
      type="primary"
      {...rest}
      onClick={(e) => {
        onClick?.(e);
        router.history.push(to);
      }}
    >
      {t(continueLabelKey(to))}
    </Button>
  );
}

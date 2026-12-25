import type { VerificationCodeRequest } from "@superdl/api-client";
import { App } from "antd";
import { useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import { useRequestDeletionCode, useRequestHandleCode, useSendVerificationCode } from "../api/mutations";
import { CaptchaDismissedError, requestCaptchaToken } from "./captcha";

const RESEND_SECONDS = 60;

export type CodePurpose = VerificationCodeRequest["purpose"] | "bind_handle" | "delete_account";

/** Send a verification code to an email or E.164 phone handle with a 60 s resend countdown.
 *  Public purposes go through CAPTCHA (when enabled) and `/auth/verification-code`; `bind_handle` and
 *  `delete_account` use the signed-in `/me/handles/code` and `/me/deletion-request/code` routes. `sending` spans the CAPTCHA and the request;
 *  `send` is ignored meanwhile. */
export function useVerificationCode(purpose: CodePurpose, sentText: string) {
  const { t } = useTranslation();
  const { message } = App.useApp();
  const [countdown, setCountdown] = useState(0);
  const [sending, setSending] = useState(false);
  const inFlight = useRef(false);
  const timer = useRef<ReturnType<typeof setInterval> | null>(null);
  useEffect(() => {
    if (countdown <= 0 && timer.current) {
      clearInterval(timer.current);
      timer.current = null;
    }
  }, [countdown]);
  useEffect(
    () => () => {
      if (timer.current) clearInterval(timer.current);
    },
    [],
  );
  const started = () => {
    message.success(sentText);
    if (timer.current) clearInterval(timer.current);
    setCountdown(RESEND_SECONDS);
    timer.current = setInterval(() => setCountdown((c) => (c > 0 ? c - 1 : 0)), 1000);
  };
  const sendPublic = useSendVerificationCode({ onSuccess: started });
  const sendBind = useRequestHandleCode({ onSuccess: started });
  const sendDeletion = useRequestDeletionCode({ onSuccess: started });
  const deliver = async (handle: string): Promise<void> => {
    if (purpose === "bind_handle" || purpose === "delete_account") {
      await (purpose === "bind_handle" ? sendBind : sendDeletion).mutateAsync({ handle });
      return;
    }
    let captcha_token: string | undefined;
    try {
      captcha_token = await requestCaptchaToken();
    } catch (err) {
      if (!(err instanceof CaptchaDismissedError)) message.error(t("login.captchaUnavailable"));
      return;
    }
    await sendPublic.mutateAsync({ handle, purpose, captcha_token });
  };
  const send = (handle: string): void => {
    if (inFlight.current) return;
    inFlight.current = true;
    setSending(true);
    // A failed request is already reported by the mutation.
    void deliver(handle)
      .catch(() => undefined)
      .finally(() => {
        inFlight.current = false;
        setSending(false);
      });
  };
  return { send, countdown, sending };
}

export type VerificationCodeSender = ReturnType<typeof useVerificationCode>;

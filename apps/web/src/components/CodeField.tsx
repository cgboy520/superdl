import { Button, Form, Input, Space } from "antd";
import type { ReactNode } from "react";

import { LabelRow } from "../features/auth/LabelRow";
import type { VerificationCodeSender } from "../lib/useVerificationCode";

/** One-time code input with the "send code" button: grey with a spinner while sending, then the countdown. */
export function CodeField({
  code,
  label,
  labelExtra,
  placeholder,
  requiredMessage,
  getCodeLabel,
  onSend,
  name = "code",
}: {
  code: VerificationCodeSender;
  /** Visible label; without one the placeholder names the input. */
  label?: string;
  /** Link at the right end of the label row. */
  labelExtra?: ReactNode;
  placeholder?: string;
  requiredMessage: string;
  getCodeLabel: string;
  onSend: () => void;
  name?: string;
}) {
  const field = (
    <Space.Compact style={{ width: "100%", alignItems: "flex-start" }}>
      <Form.Item
        name={name}
        rules={[{ required: true, message: requiredMessage }]}
        style={{ flex: 1, marginBottom: 0 }}
      >
        <Input
          placeholder={placeholder}
          maxLength={8}
          inputMode="numeric"
          autoComplete="one-time-code"
          {...(label === undefined ? { "aria-label": placeholder } : {})}
        />
      </Form.Item>
      <Button disabled={code.sending || code.countdown > 0} loading={code.sending} onClick={onSend}>
        {code.countdown > 0 ? `${code.countdown}s` : getCodeLabel}
      </Button>
    </Space.Compact>
  );
  if (label !== undefined && labelExtra !== undefined) {
    return (
      <Form.Item>
        <LabelRow htmlFor={name} label={label} extra={labelExtra} />
        {field}
      </Form.Item>
    );
  }
  return (
    <Form.Item label={label} htmlFor={name}>
      {field}
    </Form.Item>
  );
}

import { fontSize, space } from "@superdl/ui";
import { Progress, Space, theme, Typography } from "antd";
import { useTranslation } from "react-i18next";

/** weak = length only; medium = 12+ characters of two classes; strong = 14+ of three. */
type PasswordStrength = "weak" | "medium" | "strong";

function passwordStrengthOf(pw: string): PasswordStrength {
  const classes = [/[a-z]/, /[A-Z]/, /\d/, /[^A-Za-z0-9]/].reduce((n, re) => n + (re.test(pw) ? 1 : 0), 0);
  if (pw.length >= 14 && classes >= 3) return "strong";
  if (pw.length >= 12 && classes >= 2) return "medium";
  return "weak";
}

/** Live strength bar under a new-password input. */
export function PasswordStrengthHint({ password }: { password: string }) {
  const { t } = useTranslation();
  const { token } = theme.useToken();
  const meta = {
    weak: { percent: 34, color: token.colorError, label: t("login.passwordStrengthWeak") },
    medium: { percent: 67, color: token.colorWarning, label: t("login.passwordStrengthMedium") },
    strong: { percent: 100, color: token.colorSuccess, label: t("login.passwordStrengthStrong") },
  }[passwordStrengthOf(password)];
  return (
    <Space size={space.sm} style={{ width: "100%" }}>
      <Progress
        percent={meta.percent}
        showInfo={false}
        strokeColor={meta.color}
        size="small"
        style={{ flex: 1, margin: 0 }}
      />
      <Typography.Text style={{ color: meta.color, fontSize: fontSize.caption, whiteSpace: "nowrap" }}>
        {meta.label}
      </Typography.Text>
    </Space>
  );
}

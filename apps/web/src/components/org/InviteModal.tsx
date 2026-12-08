/** Invite by phone or email: admins invite members, the owner also admins. The answer never tells whether an account exists. */

import { space } from "@superdl/ui";
import { HandleField } from "@superdl/ui/components";
import { App, Input, Modal, Segmented, Space, Typography } from "antd";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import { useInvite } from "../../api/mutations";
import { useSiteConfig } from "../../api/queries";
import { isEmail, isPhone } from "../../features/auth/handles";
import { useHandleField } from "../../features/auth/useHandleField";
import { Field } from "../Field";

type Role = "member" | "admin";

export function InviteModal({ open, owner, onClose }: { open: boolean; owner: boolean; onClose: () => void }) {
  const { t } = useTranslation();
  const { message } = App.useApp();
  const { data: site } = useSiteConfig();
  const handleField = useHandleField();
  const [handle, setHandle] = useState<string | undefined>(undefined);
  const [role, setRole] = useState<Role>("member");
  const [remark, setRemark] = useState("");
  const invite = useInvite({
    onSuccess: () => {
      message.success(t("org.invitations.sent"));
      setHandle(undefined);
      setRole("member");
      setRemark("");
      onClose();
    },
  });
  const valid = handle !== undefined && (isEmail(handle) || isPhone(handle));
  const label = site?.primary_handle === "phone" ? t("login.handlePhoneOrEmail") : t("login.handleEmailOrPhone");
  return (
    <Modal
      title={t("org.invitations.inviteTitle")}
      open={open}
      onCancel={onClose}
      onOk={() => invite.mutate({ handle: handle ?? "", role, remark: remark.trim() || null })}
      okText={t("org.invitations.send")}
      okButtonProps={{ disabled: !valid }}
      confirmLoading={invite.isPending}
    >
      <Space orientation="vertical" size={space.md} style={{ width: "100%" }}>
        <Typography.Text type="secondary">{t("org.invitations.inviteHint")}</Typography.Text>
        <Field label={label} required>
          <HandleField {...handleField} value={handle} onChange={setHandle} aria-label={label} />
        </Field>
        <Field label={t("org.invitations.role")} required>
          <div>
            <Segmented<Role>
              value={role}
              onChange={setRole}
              options={[
                { value: "member", label: t("org.role.member") },
                { value: "admin", label: t("org.role.admin"), disabled: !owner },
              ]}
            />
          </div>
        </Field>
        <Field label={t("org.members.remark")} hint={t("org.members.remarkHint")}>
          <Input
            value={remark}
            maxLength={64}
            onChange={(e) => setRemark(e.target.value)}
            aria-label={t("org.members.remark")}
          />
        </Field>
      </Space>
    </Modal>
  );
}

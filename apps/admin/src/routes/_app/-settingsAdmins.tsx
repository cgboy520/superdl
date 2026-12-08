/** Admins: the account list with create, role, enable / disable, password and two-factor reset (super admin), and every role's own password and recovery codes. */

import { useQueryClient } from "@tanstack/react-query";
import { useNavigate } from "@tanstack/react-router";
import { Alert, App, Button, Card, Form, Input, Modal, Select, Space, Table, Tag } from "antd";
import type { TableColumnsType } from "antd";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import type { AdminAccountOut } from "@superdl/api-client";
import { adminColors, fontSize, formatDateTime, space, useApiErrorText } from "@superdl/ui";
import { CopyButton, EmptyState, Mono, RowActions, RowMoreMenu, TableErrorEmpty } from "@superdl/ui/components";

import {
  isApiError,
  useAdminAccounts,
  useChangeOwnPassword,
  useCreateAdminAccount,
  useRegenerateRecoveryCodes,
  useResetAdminMfa,
  useResetAdminPassword,
  useUpdateAdminAccount,
} from "../../api";
import { ActionButton } from "../../components/ActionButton";
import { HelpLink } from "../../components/HelpLink";
import { ALL_ROLES, ROLE_LABEL_KEY, type Role } from "../../lib/menu";
import { useAuth } from "../../stores/auth";

const MIN_PASSWORD = 12;

/** Own password and recovery codes; changing the password signs this session out. */
function MyAccount() {
  const { t } = useTranslation();
  const errText = useApiErrorText();
  const { message } = App.useApp();
  const navigate = useNavigate();
  const { logout } = useAuth();
  const [open, setOpen] = useState(false);
  const [codes, setCodes] = useState<string[] | null>(null);
  const [form] = Form.useForm<{ current_password: string; new_password: string }>();
  const changeOwn = useChangeOwnPassword();
  const regenerate = useRegenerateRecoveryCodes();

  const submit = async () => {
    let values: { current_password: string; new_password: string };
    try {
      values = await form.validateFields();
    } catch {
      return;
    }
    try {
      await changeOwn.mutateAsync({ data: values });
      message.success(t("admins.ownPasswordChanged"));
      setOpen(false);
      await logout();
      void navigate({ to: "/login" });
    } catch (e) {
      message.error(errText(e));
    }
  };

  return (
    <>
      <Button
        onClick={() => {
          form.resetFields();
          setOpen(true);
        }}
      >
        {t("admins.changeOwnPassword")}
      </Button>
      <ActionButton
        label={t("admins.regenCodes")}
        title={t("admins.regenCodes")}
        mode="confirm"
        consequence={t("admins.regenCodesConsequence")}
        size="middle"
        triggerDanger={false}
        onSubmit={async () => {
          setCodes((await regenerate.mutateAsync()).recovery_codes);
        }}
      />
      <Modal
        open={open}
        title={t("admins.changeOwnPassword")}
        okText={t("admins.changeOwnPassword")}
        okButtonProps={{ loading: changeOwn.isPending }}
        onCancel={() => setOpen(false)}
        onOk={() => void submit()}
      >
        <Alert type="info" showIcon style={{ marginBottom: space.md }} title={t("admins.selfChangeSignsOut")} />
        <Form form={form} layout="vertical">
          <Form.Item name="current_password" label={t("admins.currentPassword")} rules={[{ required: true }]}>
            <Input.Password autoComplete="current-password" />
          </Form.Item>
          <Form.Item
            name="new_password"
            label={t("admins.newPassword")}
            rules={[{ required: true, min: MIN_PASSWORD, message: t("admins.passwordRule", { min: MIN_PASSWORD }) }]}
          >
            <Input.Password autoComplete="new-password" />
          </Form.Item>
        </Form>
      </Modal>
      <Modal
        open={codes != null}
        title={t("admins.regenCodesTitle")}
        footer={
          <Button type="primary" onClick={() => setCodes(null)}>
            {t("admins.regenCodesClose")}
          </Button>
        }
        onCancel={() => setCodes(null)}
      >
        <Alert type="warning" showIcon style={{ marginBottom: space.md }} title={t("admins.regenCodesHint")} />
        <Card size="small">
          <CopyButton text={(codes ?? []).join("\n")} label={t("login.recoveryCopy")} />
          <div style={{ marginTop: space.sm, fontSize: fontSize.caption, lineHeight: 1.8 }}>
            {(codes ?? []).map((c) => (
              <Mono block key={c}>
                {c}
              </Mono>
            ))}
          </div>
        </Card>
      </Modal>
    </>
  );
}

function Accounts({ createOpen, onCreateClose }: { createOpen: boolean; onCreateClose: () => void }) {
  const { t } = useTranslation();
  const errText = useApiErrorText();
  const { message } = App.useApp();
  const qc = useQueryClient();
  const { admin: me } = useAuth();
  const { data, queryKey, isLoading, isError, error, refetch } = useAdminAccounts();
  const [pwdTarget, setPwdTarget] = useState<AdminAccountOut | null>(null);
  const [createForm] = Form.useForm<{ username: string; password: string; role: Role }>();
  const [pwdForm] = Form.useForm<{ password: string }>();
  const create = useCreateAdminAccount();
  const update = useUpdateAdminAccount();
  const resetPwd = useResetAdminPassword();
  const resetMfa = useResetAdminMfa();
  const refresh = () => void qc.invalidateQueries({ queryKey });
  const roleOptions = ALL_ROLES.map((r) => ({ value: r, label: t(ROLE_LABEL_KEY[r]) }));

  const changeRole = async (row: AdminAccountOut, role: Role) => {
    try {
      await update.mutateAsync({ id: row.id, data: { role } });
      message.success(t("admins.roleChanged"));
      refresh();
    } catch (e) {
      message.error(errText(e, t("common.saveFailed")));
    }
  };

  const submitCreate = async () => {
    let values: { username: string; password: string; role: Role };
    try {
      values = await createForm.validateFields();
    } catch {
      return;
    }
    try {
      await create.mutateAsync({ data: values });
      message.success(t("admins.created"));
      onCreateClose();
      refresh();
    } catch (e) {
      message.error(errText(e, t("common.createFailed")));
    }
  };

  const submitPwd = async () => {
    if (!pwdTarget) return;
    let values: { password: string };
    try {
      values = await pwdForm.validateFields();
    } catch {
      return;
    }
    try {
      await resetPwd.mutateAsync({ id: pwdTarget.id, data: values });
      message.success(t("admins.passwordReset"));
      setPwdTarget(null);
      refresh();
    } catch (e) {
      message.error(errText(e));
    }
  };

  const columns: TableColumnsType<AdminAccountOut> = [
    {
      title: t("admins.colUsername"),
      dataIndex: "username",
      key: "username",
      render: (v: string) => <Mono>{v}</Mono>,
    },
    {
      title: t("admins.colRole"),
      dataIndex: "role",
      key: "role",
      width: 170,
      render: (role: Role, row) =>
        row.id === me?.id ? (
          t(ROLE_LABEL_KEY[role])
        ) : (
          <Select
            size="small"
            style={{ width: 150 }}
            aria-label={t("admins.colRole")}
            value={role}
            options={roleOptions}
            onChange={(next: Role) => void changeRole(row, next)}
          />
        ),
    },
    {
      title: t("admins.colStatus"),
      dataIndex: "status",
      key: "status",
      width: 100,
      render: (s: string) => (
        <Tag color={s === "active" ? adminColors.positive : adminColors.textMuted}>
          {s === "active" ? t("admins.statusActive") : t("admins.statusDisabled")}
        </Tag>
      ),
    },
    {
      title: t("admins.colMfa"),
      key: "mfa",
      width: 110,
      render: (_: unknown, row) => (row.totp_enabled ? t("admins.mfaBound") : t("admins.mfaUnbound")),
    },
    {
      title: t("admins.colCreatedAt"),
      dataIndex: "created_at",
      key: "created_at",
      width: 170,
      render: (v: string) => formatDateTime(v),
    },
    {
      title: t("admins.colActions"),
      key: "actions",
      width: 170,
      render: (_: unknown, row) => {
        const selfNote = row.id === me?.id ? t("admins.cannotChangeSelf") : undefined;
        const active = row.status === "active";
        return (
          <RowActions
            primary={
              <Button
                size="small"
                onClick={() => {
                  pwdForm.resetFields();
                  setPwdTarget(row);
                }}
              >
                {t("admins.resetPassword")}
              </Button>
            }
            more={
              <RowMoreMenu>
                <ActionButton
                  label={active ? t("admins.disable") : t("admins.enable")}
                  title={active ? t("admins.disableTitle") : t("admins.enableTitle")}
                  type="text"
                  mode={active ? "confirm" : undefined}
                  target={row.username}
                  consequence={t("admins.disableConsequence")}
                  danger={active}
                  disabledReason={selfNote}
                  onSubmit={async () => {
                    await update.mutateAsync({ id: row.id, data: { status: active ? "disabled" : "active" } });
                    refresh();
                  }}
                />
                {row.totp_enabled && (
                  <ActionButton
                    label={t("admins.resetMfa")}
                    title={t("admins.resetMfa")}
                    type="text"
                    mode="confirm"
                    target={row.username}
                    consequence={t("admins.resetMfaConsequence")}
                    danger
                    disabledReason={selfNote}
                    onSubmit={async () => {
                      await resetMfa.mutateAsync({ id: row.id });
                      refresh();
                    }}
                  />
                )}
              </RowMoreMenu>
            }
          />
        );
      },
    },
  ];

  return (
    <>
      <Table<AdminAccountOut>
        rowKey="id"
        size="small"
        loading={isLoading}
        scroll={{ x: 860 }}
        locale={{
          emptyText: isError ? (
            <TableErrorEmpty
              isError
              isForbidden={isApiError(error) && error.status === 403}
              onRetry={() => void refetch()}
            />
          ) : (
            <EmptyState scene="list" compact />
          ),
        }}
        dataSource={data ?? []}
        columns={columns}
        pagination={false}
      />

      <Modal
        open={createOpen}
        title={t("admins.create")}
        okText={t("admins.create")}
        okButtonProps={{ loading: create.isPending }}
        onCancel={onCreateClose}
        afterClose={() => createForm.resetFields()}
        onOk={() => void submitCreate()}
      >
        <Form form={createForm} layout="vertical">
          <Form.Item
            name="username"
            label={t("admins.colUsername")}
            rules={[{ required: true, pattern: /^[a-zA-Z0-9._-]{3,64}$/, message: t("admins.usernameRule") }]}
          >
            <Input autoComplete="off" />
          </Form.Item>
          <Form.Item
            name="password"
            label={t("admins.password")}
            rules={[{ required: true, min: MIN_PASSWORD, message: t("admins.passwordRule", { min: MIN_PASSWORD }) }]}
          >
            <Input.Password autoComplete="new-password" />
          </Form.Item>
          <Form.Item name="role" label={t("admins.colRole")} initialValue="ops" rules={[{ required: true }]}>
            <Select options={roleOptions} />
          </Form.Item>
        </Form>
      </Modal>

      <Modal
        open={pwdTarget != null}
        title={t("admins.resetPasswordFor", { name: pwdTarget?.username ?? "" })}
        okText={t("admins.resetPassword")}
        okButtonProps={{ danger: true, loading: resetPwd.isPending }}
        onCancel={() => setPwdTarget(null)}
        onOk={() => void submitPwd()}
      >
        <Alert type="warning" showIcon style={{ marginBottom: space.md }} title={t("admins.resetSignsOut")} />
        <Form form={pwdForm} layout="vertical">
          <Form.Item
            name="password"
            label={t("admins.newPassword")}
            rules={[{ required: true, min: MIN_PASSWORD, message: t("admins.passwordRule", { min: MIN_PASSWORD }) }]}
          >
            <Input.Password autoComplete="new-password" />
          </Form.Item>
        </Form>
      </Modal>
    </>
  );
}

export function AdminsSection() {
  const { t } = useTranslation();
  const { admin: me } = useAuth();
  const isSuperAdmin = me?.role === "admin";
  const [createOpen, setCreateOpen] = useState(false);
  return (
    <Card
      title={t("settings.section.admins")}
      extra={
        isSuperAdmin ? (
          <Button type="primary" onClick={() => setCreateOpen(true)}>
            {t("admins.create")}
          </Button>
        ) : null
      }
    >
      <Space size={space.sm} wrap style={{ marginBottom: space.md }}>
        <MyAccount />
      </Space>
      {isSuperAdmin && <Accounts createOpen={createOpen} onCreateClose={() => setCreateOpen(false)} />}
      <div style={{ marginTop: space.md }}>
        <HelpLink topic="admins.role">{t("admins.help")}</HelpLink>
      </div>
    </Card>
  );
}

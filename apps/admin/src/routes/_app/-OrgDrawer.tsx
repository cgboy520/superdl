/** Organization drawer (?org=<uuid>): code, members and invitations, storage mounts (path and account, never the key), link to its gateways; dissolve and remove a member (ops), transfer ownership (super admin), each with an optional note. */

import { drawerWidth, formatDateTime, orgMountErrorMap, orgMountStatusMap, space } from "@superdl/ui";
import { EntityHeader, Mono, StatusTag, TableErrorEmpty, type KeyValueItem } from "@superdl/ui/components";
import { Link } from "@tanstack/react-router";
import { Drawer, Skeleton, Space, Table, Tag, Typography } from "antd";
import { useTranslation } from "react-i18next";

import {
  type AdminOrgDetailOut,
  isApiError,
  useAdminDissolveOrg,
  useAdminOrg,
  useAdminRemoveOrgMember,
  useAdminTransferOrg,
} from "../../api";
import { ActionButton } from "../../components/ActionButton";
import { FailureCause } from "../../components/FailureCause";
import { TenantLink } from "../../components/TenantLink";
import { canWriteOps, useAdminRole } from "../../stores/auth";

type Member = AdminOrgDetailOut["member_list"][number];
type Invitation = AdminOrgDetailOut["invitations"][number];
type Mount = AdminOrgDetailOut["mounts"][number];

/** A member as echoed at the top of an action dialog: id plus the masked contact, or the username of an account the organization created. */
function memberTarget(m: Member): string {
  return `#${String(m.user_id)} · ${m.managed ? (m.username ?? "") : m.contact_masked}`;
}

export function OrgDrawer({
  uuid,
  onClose,
  onChanged,
}: {
  uuid: string | null;
  onClose: () => void;
  onChanged: () => void;
}) {
  const { t } = useTranslation(["admin", "shared"]);
  const role = useAdminRole();
  const ops = canWriteOps(role);
  const superAdmin = role === "admin";
  const q = useAdminOrg(uuid);
  const dissolve = useAdminDissolveOrg();
  const remove = useAdminRemoveOrgMember();
  const transfer = useAdminTransferOrg();
  const org = q.data;
  const active = org?.status === "active";
  const done = () => {
    void q.refetch();
    onChanged();
  };

  const meta: KeyValueItem[] = org
    ? [
        { label: t("orgs.colCode"), value: <Mono>{org.code}</Mono> },
        {
          label: t("orgs.colOwner"),
          value: org.owner_user_id ? (
            <Space size={space.xs}>
              <TenantLink id={org.owner_user_id} />
              {org.owner_contact_masked}
            </Space>
          ) : null,
        },
        { label: t("orgs.colMembers"), value: org.members },
        { label: t("orgs.colPending"), value: org.pending_invitations },
        { label: t("orgs.colCreated"), value: formatDateTime(org.created_at) },
        ...(org.dissolved_at ? [{ label: t("orgs.colDissolved"), value: formatDateTime(org.dissolved_at) }] : []),
      ]
    : [];

  return (
    <Drawer
      open={uuid !== null}
      onClose={onClose}
      size={drawerWidth.lg}
      title={t("orgs.drawerTitle")}
      extra={
        org && (
          <Link to="/netgw" search={{ org: org.uuid }}>
            {t("orgs.viewGateways")}
          </Link>
        )
      }
    >
      {q.isError ? (
        <TableErrorEmpty
          isError
          compact
          isForbidden={isApiError(q.error) && q.error.status === 403}
          onRetry={() => void q.refetch()}
        />
      ) : !org ? (
        <Skeleton active />
      ) : (
        <Space orientation="vertical" size={space.lg} style={{ width: "100%" }}>
          <EntityHeader
            size="drawer"
            name={org.name}
            subtitle={<Mono>{org.uuid}</Mono>}
            status={<Tag color={active ? "green" : undefined}>{t(`orgs.status.${org.status}`)}</Tag>}
            meta={meta}
            actions={
              <ActionButton
                label={t("orgs.dissolve")}
                title={t("orgs.dissolveTitle")}
                mode="note"
                consequence={t("orgs.dissolveConsequence")}
                target={`${org.name} · ${org.code}`}
                danger
                size="middle"
                disabledReason={!ops ? t("common.opsOnly") : active ? undefined : t("orgs.alreadyDissolved")}
                onSubmit={async (reason) => {
                  await dissolve.mutateAsync({ uuid: org.uuid, data: { reason } });
                  done();
                }}
              />
            }
          />
          <div>
            <Typography.Title level={5}>{t("orgs.membersTitle")}</Typography.Title>
            <Table<Member>
              rowKey="user_id"
              size="small"
              pagination={false}
              scroll={{ x: 720 }}
              dataSource={org.member_list}
              locale={{ emptyText: t("orgs.noMembers") }}
              columns={[
                { title: "ID", width: 80, render: (_, m) => <TenantLink id={m.user_id} /> },
                {
                  title: t("orgs.colEmail"),
                  render: (_, m) =>
                    m.managed ? (
                      <Space size={space.xs}>
                        <Mono>{m.username ?? ""}</Mono>
                        <Tag variant="filled" color="purple">
                          {t("orgs.managedTag")}
                        </Tag>
                      </Space>
                    ) : (
                      m.contact_masked
                    ),
                },
                { title: t("orgs.colRole"), render: (_, m) => t(`orgs.role.${m.role}`) },
                {
                  title: t("orgs.colAccount"),
                  render: (_, m) => (m.login_disabled ? t("orgs.loginDisabled") : t(`orgs.account.${m.status}`)),
                },
                { title: t("orgs.colJoined"), render: (_, m) => formatDateTime(m.joined_at) },
                {
                  title: t("orgs.colActions"),
                  render: (_, m) => (
                    <Space size={space.xs}>
                      <ActionButton
                        label={t("orgs.makeOwner")}
                        title={t("orgs.transferTitle")}
                        mode="note"
                        consequence={t("orgs.transferConsequence")}
                        target={memberTarget(m)}
                        disabledReason={
                          !superAdmin
                            ? t("common.adminOnly")
                            : !active
                              ? t("orgs.alreadyDissolved")
                              : m.managed
                                ? t("orgs.managedNotOwner")
                                : m.role === "owner"
                                  ? t("orgs.alreadyOwner")
                                  : undefined
                        }
                        onSubmit={async (reason) => {
                          await transfer.mutateAsync({ uuid: org.uuid, data: { user_id: m.user_id, reason } });
                          done();
                        }}
                      />
                      <ActionButton
                        label={t("orgs.remove")}
                        title={t("orgs.removeTitle")}
                        mode="note"
                        consequence={t("orgs.removeConsequence")}
                        target={memberTarget(m)}
                        danger
                        disabledReason={
                          !ops
                            ? t("common.opsOnly")
                            : !active
                              ? t("orgs.alreadyDissolved")
                              : m.managed
                                ? t("orgs.managedNotRemovable")
                                : m.role === "owner"
                                  ? t("orgs.ownerNotRemovable")
                                  : undefined
                        }
                        onSubmit={async (reason) => {
                          await remove.mutateAsync({ uuid: org.uuid, data: { user_id: m.user_id, reason } });
                          done();
                        }}
                      />
                    </Space>
                  ),
                },
              ]}
            />
          </div>
          <div>
            <Typography.Title level={5}>{t("orgs.mountsTitle")}</Typography.Title>
            <Table<Mount>
              rowKey="uuid"
              size="small"
              pagination={false}
              scroll={{ x: 720 }}
              dataSource={org.mounts}
              locale={{ emptyText: t("orgs.noMounts") }}
              columns={[
                { title: t("orgs.colMountPath"), render: (_, m) => <Mono>{m.mount_path}</Mono> },
                {
                  title: t("orgs.colMountSource"),
                  render: (_, m) => (
                    <Space orientation="vertical" size={0}>
                      <Mono>{m.ceph_path ?? ""}</Mono>
                      <Typography.Text type="secondary">
                        <Mono>{`client.${m.ceph_user ?? ""}`}</Mono>
                      </Typography.Text>
                    </Space>
                  ),
                },
                {
                  title: t("orgs.colMountMode"),
                  render: (_, m) =>
                    `${m.read_only ? t("orgs.mountReadOnly") : t("orgs.mountReadWrite")}${m.enabled ? "" : ` · ${t("orgs.mountDisabled")}`}`,
                },
                {
                  title: t("orgs.colStatus"),
                  render: (_, m) => (
                    <Space orientation="vertical" size={0}>
                      <StatusTag map={orgMountStatusMap} value={m.status} variant="badge" />
                      {m.status === "failed" && m.error_code && (
                        <FailureCause label={t(orgMountErrorMap[m.error_code].labelKey)} raw={m.last_error} />
                      )}
                    </Space>
                  ),
                },
              ]}
            />
          </div>
          <div>
            <Typography.Title level={5}>{t("orgs.invitationsTitle")}</Typography.Title>
            <Table<Invitation>
              rowKey="uuid"
              size="small"
              pagination={false}
              scroll={{ x: 640 }}
              dataSource={org.invitations}
              locale={{ emptyText: t("orgs.noInvitations") }}
              columns={[
                { title: t("orgs.colEmail"), render: (_, i) => i.handle_masked },
                { title: t("orgs.colRole"), render: (_, i) => t(`orgs.role.${i.role}`) },
                { title: t("orgs.colStatus"), render: (_, i) => t(`orgs.invitation.${i.status}`) },
                { title: t("orgs.colCreated"), render: (_, i) => formatDateTime(i.created_at) },
                { title: t("orgs.colExpires"), render: (_, i) => formatDateTime(i.expires_at) },
              ]}
            />
          </div>
        </Space>
      )}
    </Drawer>
  );
}

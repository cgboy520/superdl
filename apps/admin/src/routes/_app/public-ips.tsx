/** Public IPs, two tabs: the addresses with what each is bound to (add, disable, take back, delete) and the binding records, live and past, by address, user and status. */

import {
  controlWidth,
  flattenPages,
  formatDateTime,
  POLL,
  publicIpStateMap,
  space,
  useApiErrorText,
  useAutoRefresh,
  useUrlCommittedInput,
  useUrlFilters,
} from "@superdl/ui";
import {
  CursorTable,
  EmptyState,
  FilterBar,
  GatedButton,
  Mono,
  PageContainer,
  StatusTag,
  TableErrorEmpty,
} from "@superdl/ui/components";
import { createFileRoute, Link, useNavigate } from "@tanstack/react-router";
import { App, Button, Card, Form, Input, Modal, Select, Space, Table, Tabs, Tag, Typography } from "antd";
import type { TableColumnsType } from "antd";
import { useCallback, useState } from "react";
import { useTranslation } from "react-i18next";

import {
  type AdminPublicIpBindingOut,
  type AdminPublicIpOut,
  useAdminAddPublicIp,
  useAdminDeletePublicIp,
  useAdminPublicIpBindings,
  useAdminPublicIps,
  useAdminReleasePublicIp,
  useAdminUpdatePublicIp,
} from "../../api";
import { ActionButton } from "../../components/ActionButton";
import { HelpLink } from "../../components/HelpLink";
import { TenantLink } from "../../components/TenantLink";
import { canWriteOps, useAdminRole } from "../../stores/auth";

const BINDING_STATUSES = ["active", "releasing", "released"] as const;
type BindingStatus = (typeof BINDING_STATUSES)[number];

/** Release reason code → locale key; a code the page does not know is shown as it is. */
const REASON_KEY = {
  user: "publicIps.reason.user",
  admin: "publicIps.reason.admin",
  instance_released: "publicIps.reason.instance_released",
  unpaid: "publicIps.reason.unpaid",
} as const;

const IPV4 = /^(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|1?\d?\d)$/;

export interface PublicIpsSearch {
  tab?: "records";
  address?: string;
  user_id?: number;
  status?: BindingStatus;
}

export function publicIpsValidateSearch(search: Record<string, unknown>): PublicIpsSearch {
  const out: PublicIpsSearch = {};
  if (search.tab === "records") out.tab = "records";
  if (typeof search.address === "string" && IPV4.test(search.address)) out.address = search.address;
  const uid = Number(search.user_id);
  if (Number.isInteger(uid) && uid > 0) out.user_id = uid;
  if (BINDING_STATUSES.includes(search.status as BindingStatus)) out.status = search.status as BindingStatus;
  return out;
}

export const Route = createFileRoute("/_app/public-ips")({
  validateSearch: publicIpsValidateSearch,
  component: PublicIpsPage,
});

function InstanceCell({ binding }: { binding: AdminPublicIpBindingOut }) {
  return (
    <Space orientation="vertical" size={0}>
      <Link to="/instances" search={{ q: binding.instance_uuid, instance: binding.instance_uuid }}>
        {binding.instance_name}
      </Link>
      <Typography.Text type="secondary">
        <TenantLink id={binding.user_id} />
      </Typography.Text>
    </Space>
  );
}

function portsText(binding: AdminPublicIpBindingOut): string {
  return binding.ports.map((p) => `${p.protocol ?? "TCP"} ${p.port}`).join(", ");
}

interface AddValues {
  address: string;
  bind_address?: string;
  note?: string;
}

function AddModal({ onClose }: { onClose: () => void }) {
  const { t } = useTranslation();
  const errText = useApiErrorText();
  const { message } = App.useApp();
  const [form] = Form.useForm<AddValues>();
  const add = useAdminAddPublicIp({
    mutation: {
      onSuccess: () => {
        message.success(t("common.actionDone", { action: t("publicIps.add") }));
        onClose();
      },
      onError: (e) => void message.error(errText(e, t("common.actionFailed", { action: t("publicIps.add") }))),
    },
  });
  const ipRule = { pattern: IPV4, message: t("publicIps.badAddress") };
  return (
    <Modal
      open
      title={t("publicIps.add")}
      onCancel={onClose}
      okText={t("publicIps.add")}
      okButtonProps={{ loading: add.isPending }}
      onOk={() =>
        void form.validateFields().then(
          (v) =>
            add.mutate({
              address: v.address.trim(),
              bind_address: v.bind_address?.trim() || null,
              note: v.note?.trim() || null,
            }),
          () => undefined,
        )
      }
    >
      <Form form={form} layout="vertical">
        <Form.Item name="address" label={t("publicIps.colAddress")} rules={[{ required: true }, ipRule]}>
          <Input autoFocus maxLength={15} />
        </Form.Item>
        <Form.Item
          name="bind_address"
          label={t("publicIps.internal")}
          rules={[ipRule]}
          extra={<HelpLink topic="publicip.add">{t("publicIps.internalHelp")}</HelpLink>}
        >
          <Input maxLength={15} />
        </Form.Item>
        <Form.Item name="note" label={t("publicIps.colNote")}>
          <Input maxLength={200} />
        </Form.Item>
      </Form>
    </Modal>
  );
}

function AddressesTab({ q, writable }: { q: ReturnType<typeof useAdminPublicIps>; writable: boolean }) {
  const { t } = useTranslation();
  const update = useAdminUpdatePublicIp();
  const del = useAdminDeletePublicIp();
  const release = useAdminReleasePublicIp();
  const gate = writable ? undefined : t("common.opsOnly");
  const rows = q.data ?? [];

  const columns: TableColumnsType<AdminPublicIpOut> = [
    {
      title: t("publicIps.colAddress"),
      width: 260,
      render: (_, ip) => (
        <Space orientation="vertical" size={0}>
          <Mono>{ip.address}</Mono>
          {ip.bind_address !== ip.address && (
            <Typography.Text type="secondary">
              {t("publicIps.internal")} <Mono>{ip.bind_address}</Mono>
            </Typography.Text>
          )}
        </Space>
      ),
    },
    {
      title: t("publicIps.colState"),
      width: 170,
      render: (_, ip) => (
        <Space size={space.xs}>
          {ip.binding ? (
            <StatusTag map={publicIpStateMap} value={ip.binding.state} variant="badge" />
          ) : ip.status === "available" ? (
            <Tag>{t("publicIps.free")}</Tag>
          ) : null}
          {ip.status === "disabled" && <Tag>{t("publicIps.disabled")}</Tag>}
        </Space>
      ),
    },
    {
      title: t("publicIps.colInstance"),
      width: 220,
      render: (_, ip) => (ip.binding ? <InstanceCell binding={ip.binding} /> : "—"),
    },
    { title: t("publicIps.colPorts"), render: (_, ip) => (ip.binding ? portsText(ip.binding) : "—") },
    {
      title: t("publicIps.colPaidThrough"),
      width: 180,
      render: (_, ip) => (ip.binding ? formatDateTime(ip.binding.paid_through) : "—"),
    },
    { title: t("publicIps.colNote"), render: (_, ip) => ip.note ?? "—" },
    {
      title: t("publicIps.colActions"),
      width: 220,
      render: (_, ip) => {
        const binding = ip.binding;
        const target = ip.address;
        return (
          <Space size={space.xs}>
            <ActionButton
              label={ip.status === "available" ? t("publicIps.disable") : t("publicIps.enable")}
              title={ip.status === "available" ? t("publicIps.disable") : t("publicIps.enable")}
              disabledReason={gate}
              onSubmit={async () => {
                await update.mutateAsync({
                  id: ip.id,
                  data: { status: ip.status === "available" ? "disabled" : "available" },
                });
                void q.refetch();
              }}
            />
            {binding?.status === "active" ? (
              <ActionButton
                label={t("publicIps.release")}
                title={t("publicIps.release")}
                mode="confirm"
                danger
                target={`${target} · ${binding.instance_name}`}
                consequence={t("publicIps.releaseConsequence")}
                disabledReason={gate}
                onSubmit={async () => {
                  await release.mutateAsync(binding.uuid);
                  void q.refetch();
                }}
              />
            ) : (
              <ActionButton
                label={t("publicIps.delete")}
                title={t("publicIps.delete")}
                mode="confirm"
                danger
                target={target}
                consequence={t("publicIps.deleteConsequence")}
                disabledReason={gate ?? (binding ? t("publicIps.releasing") : undefined)}
                onSubmit={async () => {
                  await del.mutateAsync(ip.id);
                  void q.refetch();
                }}
              />
            )}
          </Space>
        );
      },
    },
  ];

  return (
    <Card>
      {q.isError ? (
        <TableErrorEmpty isError onRetry={() => void q.refetch()} />
      ) : rows.length === 0 && !q.isLoading ? (
        <EmptyState description={t("publicIps.empty")} />
      ) : (
        <Table<AdminPublicIpOut>
          rowKey="id"
          loading={q.isLoading}
          pagination={false}
          scroll={{ x: 1200 }}
          dataSource={rows}
          columns={columns}
        />
      )}
    </Card>
  );
}

function RecordsTab() {
  const { t } = useTranslation(["admin", "shared"]);
  const navigate = useNavigate({ from: "/public-ips" });
  const { address, user_id: userId, status } = Route.useSearch();
  const commit = useCallback(
    (patch: Partial<Pick<PublicIpsSearch, "address" | "user_id" | "status">>) =>
      void navigate({ to: "/public-ips", replace: true, search: (prev) => ({ ...prev, ...patch }) }),
    [navigate],
  );
  const commitAddress = useCallback(
    (next: string | undefined) => commit({ address: next && IPV4.test(next) ? next : undefined }),
    [commit],
  );
  const commitUser = useCallback(
    (next: string | undefined) => {
      const id = Number(next);
      commit({ user_id: Number.isInteger(id) && id > 0 ? id : undefined });
    },
    [commit],
  );
  const addressInput = useUrlCommittedInput(address, commitAddress);
  const userInput = useUrlCommittedInput(userId ? String(userId) : undefined, commitUser);
  const filters = useUrlFilters({
    search: { address, user_id: userId, status },
    keys: ["address", "user_id", "status"],
    commit,
  });
  const q = useAdminPublicIpBindings({
    ...(address ? { address } : {}),
    ...(userId ? { user_id: userId } : {}),
    ...(status ? { status } : {}),
  });

  return (
    <>
      <FilterBar hasFilter={filters.hasFilter} onClear={filters.clear}>
        <Input.Search
          allowClear
          placeholder={t("publicIps.colAddress")}
          style={{ width: controlWidth.md }}
          value={addressInput.value}
          onChange={(e) => addressInput.setValue(e.target.value)}
          onSearch={(v) => commitAddress(v.trim() || undefined)}
        />
        <Input.Search
          allowClear
          placeholder={t("publicIps.userId")}
          style={{ width: controlWidth.sm }}
          value={userInput.value}
          onChange={(e) => userInput.setValue(e.target.value)}
          onSearch={(v) => commitUser(v.trim() || undefined)}
        />
        <Select
          allowClear
          placeholder={t("common.statusFilter")}
          style={{ width: controlWidth.sm }}
          value={status}
          onChange={(v: BindingStatus | undefined) => commit({ status: v })}
          options={BINDING_STATUSES.map((s) => ({ value: s, label: t(`publicIps.status.${s}`) }))}
        />
      </FilterBar>
      <CursorTable<AdminPublicIpBindingOut>
        query={q}
        rows={flattenPages(q.data)}
        emptyNode={
          <EmptyState
            scene={filters.hasFilter ? "search" : "list"}
            compact
            description={filters.hasFilter ? undefined : t("publicIps.emptyRecords")}
            secondaryAction={
              filters.hasFilter ? (
                <Button size="small" onClick={filters.clear}>
                  {t("filter.clear", { ns: "shared" })}
                </Button>
              ) : undefined
            }
          />
        }
        rowKey="uuid"
        scroll={{ x: 1400 }}
        columns={[
          { title: t("publicIps.colAddress"), width: 150, render: (_, b) => <Mono>{b.address}</Mono> },
          { title: t("publicIps.colInstance"), width: 220, render: (_, b) => <InstanceCell binding={b} /> },
          {
            title: t("publicIps.colState"),
            width: 120,
            render: (_, b) => <StatusTag map={publicIpStateMap} value={b.state} variant="badge" />,
          },
          { title: t("publicIps.colPorts"), width: 180, render: (_, b) => portsText(b) },
          {
            title: t("publicIps.colNode"),
            width: 200,
            render: (_, b) => (b.applied_node ? <Mono>{b.applied_node}</Mono> : "—"),
          },
          { title: t("publicIps.colBound"), width: 200, dataIndex: "created_at", render: formatDateTime },
          {
            title: t("publicIps.colReleased"),
            width: 200,
            render: (_, b) => (b.released_at ? formatDateTime(b.released_at) : "—"),
          },
          {
            title: t("publicIps.colReason"),
            width: 130,
            render: (_, b) => {
              if (!b.release_reason) return "—";
              const key = (REASON_KEY as Partial<Record<string, (typeof REASON_KEY)[keyof typeof REASON_KEY]>>)[
                b.release_reason
              ];
              return key ? t(key) : b.release_reason;
            },
          },
        ]}
      />
    </>
  );
}

function PublicIpsPage() {
  const { t } = useTranslation();
  const navigate = useNavigate({ from: "/public-ips" });
  const tab = Route.useSearch({ select: (s) => s.tab }) ?? "addresses";
  const writable = canWriteOps(useAdminRole());
  const [adding, setAdding] = useState(false);
  const auto = useAutoRefresh(POLL.steady);
  const q = useAdminPublicIps({ refetchInterval: auto.refetchInterval });

  return (
    <PageContainer
      width="full"
      title={t("menu.publicIps")}
      freshness={
        tab === "addresses"
          ? {
              updatedAt: q.dataUpdatedAt,
              intervalMs: auto.intervalMs,
              paused: auto.paused,
              onTogglePause: auto.toggle,
              onRefresh: () => void q.refetch(),
              refreshing: q.isRefetching,
            }
          : undefined
      }
      extra={
        <Space size={space.md}>
          <HelpLink topic="publicip.add">{t("publicIps.help")}</HelpLink>
          <GatedButton
            type="primary"
            reason={writable ? undefined : t("common.opsOnly")}
            onClick={() => setAdding(true)}
          >
            {t("publicIps.add")}
          </GatedButton>
        </Space>
      }
    >
      <Tabs
        activeKey={tab}
        onChange={(key) =>
          void navigate({ to: "/public-ips", replace: true, search: key === "records" ? { tab: "records" } : {} })
        }
        items={[
          {
            key: "addresses",
            label: t("publicIps.tabAddresses"),
            children: <AddressesTab q={q} writable={writable} />,
          },
          { key: "records", label: t("publicIps.tabRecords"), children: <RecordsTab /> },
        ]}
      />
      {adding && (
        <AddModal
          onClose={() => {
            setAdding(false);
            void q.refetch();
          }}
        />
      )}
    </PageContainer>
  );
}

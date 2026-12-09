/** User drawer: handle, status and freeze in the head; tabs for the overview (facts + real-name block), billing, instances (quota + list) and online services. */

import {
  controlWidth,
  drawerWidth,
  flattenPages,
  fontSize,
  formatDateTime,
  instanceStatusMap,
  ledgerTypeMap,
  space,
  useApiErrorText,
  useCsvExport,
  useFormat,
} from "@superdl/ui";
import {
  CursorTable,
  DataErrorAlert,
  EmptyState,
  EntityHeader,
  KeyValue,
  Mono,
  StatusTag,
  type KeyValueItem,
} from "@superdl/ui/components";
import { useQueryClient } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import {
  App,
  Button,
  Drawer,
  Form,
  Input,
  InputNumber,
  Select,
  Skeleton,
  Space,
  Table,
  Tabs,
  Tag,
  Typography,
} from "antd";
import { useState, type ReactNode } from "react";
import { useTranslation } from "react-i18next";

import {
  type AdminInstanceOut,
  type OrderRow,
  type TenantRow,
  exportTenantLedgerCsv,
  useAdminInstances,
  useFreezeTenant,
  useOrders,
  useSetTenantQuota,
  useTenantBills,
  useTenantLedger,
  useTenantQuota,
  useSiteConfig,
  useUnfreezeTenant,
} from "../../api";
import { ActionButton } from "../../components/ActionButton";
import { HelpLink } from "../../components/HelpLink";
import { useOrderColumns } from "../../components/orderColumns";
import { SignedAmount } from "../../components/SignedAmount";
import { links } from "../../lib/links";
import { useSkuName } from "../../lib/skuName";
import { canWriteOps, useAdminRole } from "../../stores/auth";
import { AdminServicesTable } from "./-AdminServicesTable";
import { RealNameCard } from "./-RealNameCard";

export const DRAWER_TABS = ["profile", "billing", "instances", "services"] as const;
export type DrawerTab = (typeof DRAWER_TABS)[number];

/** The handle a user is shown by: masked email, masked phone or the username of an account an organization created. */
export function tenantHandle(tenant: Pick<TenantRow, "email_masked" | "phone_masked" | "username">): string {
  return tenant.email_masked ?? tenant.phone_masked ?? tenant.username ?? "-";
}

/** Freeze / unfreeze with an optional note to the user. */
/** Account status; a deleted account is neither active nor frozen. */
export function TenantStatusTag({ status }: { status: string }) {
  const { t } = useTranslation();
  if (status === "active") return <Tag color="green">{t("tenants.active")}</Tag>;
  if (status === "deleted") return <Tag>{t("tenants.deleted")}</Tag>;
  return <Tag color="red">{t("tenants.frozen")}</Tag>;
}

function TenantFreezeAction({
  tenant,
  onDone,
  size = "small",
}: {
  tenant: TenantRow;
  /** Refresh the list after a successful submit */
  onDone: () => void;
  size?: "small" | "middle";
}) {
  const { t } = useTranslation(["admin", "shared"]);
  const writable = canWriteOps(useAdminRole());
  const freeze = useFreezeTenant();
  const unfreeze = useUnfreezeTenant();
  const target = `#${tenant.id} · ${tenantHandle(tenant)}`;
  const disabledReason = writable ? undefined : t("common.opsOnly");
  if (tenant.status === "deleted") return null;
  return tenant.status === "active" ? (
    <ActionButton
      size={size}
      label={t("tenants.freeze")}
      title={t("tenants.freezeTitle")}
      mode="note"
      danger
      target={target}
      consequence={t("tenants.freezeConsequence")}
      disabledReason={disabledReason}
      onSubmit={async (reason) => {
        const r = await freeze.mutateAsync({ userId: tenant.id, data: { reason } });
        onDone();
        return t("tenants.freezeDone", { count: r.instances_stopped ?? 0 });
      }}
    />
  ) : (
    <ActionButton
      size={size}
      label={t("tenants.unfreeze")}
      title={t("tenants.unfreezeTitle")}
      mode="note"
      target={target}
      consequence={t("tenants.unfreezeConsequence")}
      disabledReason={disabledReason}
      onSubmit={async (reason) => {
        await unfreeze.mutateAsync({ userId: tenant.id, data: { reason } });
        onDone();
      }}
    />
  );
}

function DrawerSection({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section>
      <Typography.Title level={5} style={{ margin: `0 0 ${String(space.sm)}px`, fontSize: fontSize.sectionTitle }}>
        {title}
      </Typography.Title>
      {children}
    </section>
  );
}

export function TenantDrawer({
  tenant,
  dtab,
  onTabChange,
  onClose,
  onChanged,
}: {
  tenant: TenantRow | null;
  /** Drawer tab (controlled, ?dtab=) */
  dtab?: DrawerTab;
  onTabChange?: (tab: DrawerTab) => void;
  onClose: () => void;
  /** Refresh the user list after a successful freeze / unfreeze */
  onChanged: () => void;
}) {
  const { t } = useTranslation(["admin", "shared"]);
  return (
    <Drawer
      size={drawerWidth.lg}
      open={tenant !== null}
      onClose={onClose}
      title={
        tenant && (
          <EntityHeader
            size="drawer"
            name={t("tenants.drawerName", { id: tenant.id })}
            subtitle={tenantHandle(tenant)}
            status={<TenantStatusTag status={tenant.status} />}
            actions={
              <Space size={space.md}>
                <Link {...links.operations({ user: tenant.id })} style={{ fontSize: fontSize.body, fontWeight: 400 }}>
                  {t("tenants.viewRecords")}
                </Link>
                <TenantFreezeAction tenant={tenant} onDone={onChanged} size="middle" />
              </Space>
            }
          />
        )
      }
    >
      {tenant && (
        <Tabs
          activeKey={dtab ?? "profile"}
          onChange={(key) => onTabChange?.(key as DrawerTab)}
          items={[
            { key: "profile", label: t("tenants.dtab.profile"), children: <ProfileTab tenant={tenant} /> },
            { key: "billing", label: t("tenants.dtab.billing"), children: <BillingTab userId={tenant.id} /> },
            {
              key: "instances",
              label: t("tenants.dtab.instances"),
              children: <TenantInstancesTab userId={tenant.id} />,
            },
            {
              key: "services",
              label: t("tenants.dtab.services"),
              children: <AdminServicesTable userId={tenant.id} compact />,
            },
          ]}
        />
      )}
    </Drawer>
  );
}

/** Overview: account facts and the real-name block. */
function ProfileTab({ tenant }: { tenant: TenantRow }) {
  const { t } = useTranslation(["admin", "shared"]);
  const { formatMoney } = useFormat();
  const site = useSiteConfig();
  const facts: KeyValueItem[] = [
    { label: t("tenants.colBalance"), value: formatMoney(tenant.balance) },
    { label: t("tenants.colTotalConsumed"), value: formatMoney(tenant.total_consumed) },
    { label: t("tenants.colInstances"), value: tenant.instances },
    { label: t("tenants.disk"), value: `${String(tenant.disk_gb)} GB` },
    {
      label: t("tenants.org"),
      value: tenant.org ? (
        <Link to="/users" search={{ tab: "orgs", org: tenant.org.uuid }}>
          {t("tenants.orgValue", { name: tenant.org.name, role: t(`orgs.role.${tenant.org.role}`) })}
        </Link>
      ) : null,
    },
    { label: t("tenants.colCreatedAt"), value: formatDateTime(tenant.created_at) },
  ];
  return (
    <Space orientation="vertical" size={space.lg} style={{ width: "100%" }}>
      <KeyValue items={facts} columns={2} />
      {(site.data?.kyc_form != null || tenant.kyc_status === "verified") && (
        <DrawerSection title={t("tenants.kyc.title")}>
          <RealNameCard key={tenant.id} tenant={tenant} />
        </DrawerSection>
      )}
    </Space>
  );
}

/** Billing: hourly bills, ledger and orders on one screen. */
function BillingTab({ userId }: { userId: number }) {
  const { t } = useTranslation(["admin", "shared"]);
  return (
    <Space orientation="vertical" size={space.lg} style={{ width: "100%" }}>
      <DrawerSection title={t("tenants.billing.bills")}>
        <BillsTable userId={userId} />
      </DrawerSection>
      <DrawerSection title={t("tenants.billing.ledger")}>
        <LedgerTable userId={userId} />
      </DrawerSection>
      <DrawerSection title={t("tenants.billing.orders")}>
        <OrdersTable userId={userId} />
      </DrawerSection>
    </Space>
  );
}

/** The user's instances (first 100), shared by the bill filter and the instance list of the drawer. */
function useTenantInstances(userId: number) {
  const q = useAdminInstances({ user_id: userId }, { limit: 100 });
  return { rows: flattenPages(q.data), total: q.data?.pages[0]?.total ?? null, loading: q.isLoading };
}

/** Hourly bills, optionally of one instance. */
function BillsTable({ userId }: { userId: number }) {
  const { t } = useTranslation(["admin", "shared"]);
  const { formatMoney, formatHourlyPrice, formatDuration } = useFormat();
  const instances = useTenantInstances(userId).rows;
  const [instanceId, setInstanceId] = useState<number | null>(null);
  const bills = useTenantBills(userId, instanceId);

  return (
    <>
      <Select
        allowClear
        showSearch={{ optionFilterProp: "label" }}
        placeholder={t("tenants.billing.instanceFilter")}
        style={{ width: controlWidth.md, marginBottom: space.md }}
        value={instanceId}
        onChange={(v: number | undefined) => setInstanceId(v ?? null)}
        options={instances.map((i) => ({ value: i.id, label: `${i.name} (${i.uuid.slice(0, 8)})` }))}
      />
      <CursorTable
        query={bills}
        rows={flattenPages(bills.data)}
        compact
        emptyNode={
          <EmptyState
            scene={instanceId != null ? "search" : "list"}
            compact
            secondaryAction={
              instanceId != null ? (
                <Button size="small" onClick={() => setInstanceId(null)}>
                  {t("filter.clear", { ns: "shared" })}
                </Button>
              ) : undefined
            }
          />
        }
        size="small"
        rowKey="id"
        scroll={{ y: 420 }}
        columns={[
          { title: t("tenants.billing.colHour"), dataIndex: "hour_start", render: formatDateTime },
          { title: t("tenants.billing.colInstanceId"), dataIndex: "instance_id", width: 90 },
          {
            title: t("tenants.billing.colSeconds"),
            dataIndex: "seconds_used",
            align: "right",
            render: (v: number) => formatDuration(v),
          },
          {
            title: t("tenants.billing.colUnitPrice"),
            dataIndex: "unit_price",
            align: "right",
            render: (v: string) => formatHourlyPrice(v),
          },
          {
            title: t("tenants.billing.colAmount"),
            dataIndex: "amount",
            align: "right",
            render: (v: string) => formatMoney(v),
          },
        ]}
      />
    </>
  );
}

function LedgerTable({ userId }: { userId: number }) {
  const { t } = useTranslation(["admin", "shared"]);
  const { formatMoney } = useFormat();
  const ledger = useTenantLedger(userId);
  const { doExport, exporting } = useCsvExport((tz, lang) => exportTenantLedgerCsv(userId, tz, lang));

  return (
    <>
      <div style={{ marginBottom: space.sm, textAlign: "right" }}>
        <Button size="small" onClick={() => void doExport()} loading={exporting}>
          {t("common.exportCsv")}
        </Button>
      </div>
      <CursorTable
        query={ledger}
        rows={flattenPages(ledger.data)}
        compact
        emptyNode={<EmptyState scene="list" compact />}
        size="small"
        rowKey="id"
        scroll={{ y: 420 }}
        columns={[
          { title: t("tenants.billing.colTime"), dataIndex: "created_at", render: formatDateTime },
          {
            title: t("tenants.billing.colType"),
            dataIndex: "type",
            width: 90,
            render: (v: string) => <StatusTag map={ledgerTypeMap} value={v} />,
          },
          {
            title: t("tenants.billing.colAmount"),
            dataIndex: "amount",
            align: "right",
            render: (v: string) => <SignedAmount value={v} highlightNegative={false} />,
          },
          {
            title: t("tenants.billing.colBalanceAfter"),
            dataIndex: "balance_after",
            align: "right",
            render: (v: string) => formatMoney(v),
          },
          { title: t("tenants.billing.colRemark"), dataIndex: "remark", ellipsis: true },
        ]}
      />
    </>
  );
}

function OrdersTable({ userId }: { userId: number }) {
  const orders = useOrders({ user_id: userId });
  const columns = useOrderColumns({ withTenant: false });
  return (
    <CursorTable<OrderRow>
      query={orders}
      rows={flattenPages(orders.data)}
      compact
      emptyNode={<EmptyState scene="list" compact />}
      size="small"
      rowKey="order_no"
      scroll={{ y: 420 }}
      columns={columns}
    />
  );
}

/** Quota overrides and the user's instances; each row opens the instance on the instances page. */
function TenantInstancesTab({ userId }: { userId: number }) {
  const { t } = useTranslation(["admin", "shared"]);
  const skuName = useSkuName();
  const { rows, total, loading } = useTenantInstances(userId);
  return (
    <Space orientation="vertical" size={space.lg} style={{ width: "100%" }}>
      <DrawerSection title={t("tenants.quota.title")}>
        <QuotaForm userId={userId} />
      </DrawerSection>
      <DrawerSection title={t("tenants.dtab.instances")}>
        {total !== null && total > rows.length && (
          <Typography.Text type="warning" style={{ display: "block", marginBottom: space.sm }}>
            {t("tenants.instancesCapped", { shown: rows.length, total })}{" "}
            <Link to="/instances" search={{ user_id: userId }}>
              {t("common.viewAll")}
            </Link>
          </Typography.Text>
        )}
        <Table<AdminInstanceOut>
          size="small"
          rowKey="uuid"
          loading={loading}
          pagination={false}
          scroll={{ x: 720, y: 420 }}
          dataSource={rows}
          locale={{ emptyText: <EmptyState scene="list" compact /> }}
          columns={[
            {
              title: t("instances.colInstance"),
              render: (_, r) => (
                <Space orientation="vertical" size={0}>
                  <Link to="/instances" search={{ q: r.uuid, instance: r.uuid }}>
                    {r.name}
                  </Link>
                  <Typography.Text type="secondary" style={{ fontSize: fontSize.caption }}>
                    <Mono truncate={8}>{r.uuid}</Mono>
                  </Typography.Text>
                </Space>
              ),
            },
            {
              title: t("instances.colStatus"),
              dataIndex: "status",
              width: 110,
              render: (v: string) => <StatusTag map={instanceStatusMap} value={v} />,
            },
            { title: t("instances.colSpec"), render: (_, r) => skuName(r.spec, r.gpu_count) },
            {
              title: t("instances.colNode"),
              dataIndex: "node_name",
              render: (v: string | null) => (v ? <Mono>{v}</Mono> : "—"),
            },
            { title: t("instances.colCreatedAt"), dataIndex: "created_at", render: formatDateTime },
          ]}
        />
      </DrawerSection>
    </Space>
  );
}

interface QuotaValues {
  max_gpus: number | null;
  max_instances: number | null;
  max_disks: number | null;
  note: string;
}

/** Quota overrides: a blank field follows the platform default, all blank clears the override. */
function QuotaForm({ userId }: { userId: number }) {
  const { t } = useTranslation(["admin", "shared"]);
  const { message } = App.useApp();
  const errText = useApiErrorText();
  const writable = canWriteOps(useAdminRole());
  const quota = useTenantQuota(userId);
  const setQuota = useSetTenantQuota();
  const qc = useQueryClient();
  const [form] = Form.useForm<QuotaValues>();

  if (quota.isLoading) return <Skeleton active paragraph={{ rows: 2 }} />;
  if (quota.isError) return <DataErrorAlert onRetry={() => void quota.refetch()} />;
  const q = quota.data;
  if (!q) return null;

  const fields: { name: "max_gpus" | "max_instances" | "max_disks"; label: string }[] = [
    { name: "max_gpus", label: t("tenants.quota.maxGpus") },
    { name: "max_instances", label: t("tenants.quota.maxInstances") },
    { name: "max_disks", label: t("tenants.quota.maxDisks") },
  ];
  const save = async (v: QuotaValues) => {
    try {
      await setQuota.mutateAsync({
        userId,
        data: {
          max_gpus: v.max_gpus ?? null,
          max_instances: v.max_instances ?? null,
          max_disks: v.max_disks ?? null,
          note: v.note.trim() || null,
        },
      });
      message.success(t("tenants.quota.saved"));
      form.resetFields(["note"]);
      await qc.invalidateQueries({ queryKey: quota.queryKey });
    } catch (e) {
      message.error(errText(e, t("common.saveFailed")));
    }
  };

  return (
    <Space orientation="vertical" size={space.sm} style={{ width: "100%" }}>
      <Form
        form={form}
        layout="inline"
        disabled={!writable}
        initialValues={{ max_gpus: q.max_gpus, max_instances: q.max_instances, max_disks: q.max_disks, note: "" }}
        onFinish={(v) => void save(v)}
      >
        <Space wrap size={space.md}>
          {fields.map((f) => (
            <Form.Item key={f.name} name={f.name} label={f.label} style={{ marginBottom: space.sm }}>
              <InputNumber min={1} precision={0} style={{ width: 96 }} placeholder={t("tenants.quota.placeholder")} />
            </Form.Item>
          ))}
          <Form.Item name="note" label={t("tenants.quota.note")} style={{ marginBottom: space.sm }}>
            <Input style={{ width: 200 }} maxLength={200} />
          </Form.Item>
          <Form.Item style={{ marginBottom: space.sm }}>
            <Button type="primary" htmlType="submit" loading={setQuota.isPending}>
              {t("tenants.quota.save")}
            </Button>
          </Form.Item>
        </Space>
      </Form>
      <Space size={space.md} wrap>
        <Typography.Text>
          {t("tenants.quota.effective", {
            gpus: q.effective_max_gpus,
            instances: q.effective_max_instances,
            disks: q.effective_max_disks,
          })}
        </Typography.Text>
        <HelpLink topic="users.quota">{t("tenants.quota.help")}</HelpLink>
      </Space>
      {q.updated_by != null && q.updated_at && (
        <Typography.Text type="secondary" style={{ fontSize: fontSize.caption }}>
          {t("tenants.quota.updatedBy", {
            name: q.updated_by_name ?? `#${q.updated_by}`,
            time: formatDateTime(q.updated_at),
          })}
          {q.note ? ` · ${q.note}` : ""}
        </Typography.Text>
      )}
    </Space>
  );
}

/** Storage: the data-disk list (mount path, usage, cost, expiry countdown, expand / move / delete). Every disk mounts on all of the user's instances from their next start; "Add storage" expands the /data disk by default or creates a disk at a chosen path. */

import { POLL, useAutoRefresh } from "@superdl/ui";
import { type DiskOut } from "@superdl/api-client";
import { diskDailyEstimate, diskStatusMap, drawerWidth, fontSize, formatSizeGb, idemKeyOf, space } from "@superdl/ui";
import {
  DiskSizeField,
  EmptyState,
  GatedButton,
  OptionTileGroup,
  PageContainer,
  StatusTag,
  TableErrorEmpty,
  TypeConfirmModal,
} from "@superdl/ui/components";
import { createFileRoute } from "@tanstack/react-router";
import { Trans, useTranslation } from "react-i18next";
import { App, Button, Card, Drawer, Grid, Input, Modal, Skeleton, Space, Table, Tag, Typography } from "antd";
import { useState } from "react";

import { useFormat } from "@superdl/ui";
import { useCreateDisk, useDeleteDisk, useUpdateDisk } from "../api/mutations";
import { useDisks, usePolicies } from "../api/queries";
import { RealNameNotice } from "../components/Detour";
import { Field } from "../components/Field";
import { UsageCell } from "../components/storage/UsageCell";
import { HelpLink } from "../features/help/HelpLink";
import { DEFAULT_MOUNT_PATH, defaultDiskName, isValidMountPath, suggestMountPath } from "../lib/disks";
import { requireAuth } from "../lib/guard";
import { useRealName } from "../lib/useRealName";

export const Route = createFileRoute("/_console/storage")({
  beforeLoad: requireAuth,
  component: StoragePage,
});

/** Default step of the expansion controls (GB): default target = current + 50; the slider moves freely. */
const EXPAND_DEFAULT_STEP_GB = 50;
const liveDisks = (disks: DiskOut[] | undefined) => (disks ?? []).filter((d) => d.status !== "deleted");

export function DeleteDiskModal({ disk, onClose }: { disk: DiskOut | null; onClose: () => void }) {
  const { t } = useTranslation();
  const { message } = App.useApp();
  const del = useDeleteDisk({
    onSuccess: () => {
      message.success(t("storage.deleteStarted"));
      onClose();
    },
  });
  return (
    <TypeConfirmModal
      open={Boolean(disk)}
      title={t("storage.deleteModalTitle")}
      body={
        <Trans
          i18nKey="storage.deleteBody"
          values={{ name: disk?.name ?? "", size: formatSizeGb(disk?.size_gb ?? 0), path: disk?.mount_path ?? "" }}
          components={{ b: <Typography.Text strong /> }}
        />
      }
      targetName={disk?.name ?? ""}
      checkboxLabel={t("storage.ackDataWipe")}
      confirmLabel={t("storage.confirmDelete")}
      cancelLabel={t("create.cancel")}
      loading={del.isPending}
      onConfirm={() => disk && del.mutate(disk.uuid)}
      onCancel={onClose}
    />
  );
}

/** Status of a disk that is not plainly active: badge, the "provisioning" tag and the grace / frozen countdown (from the start + /policies days). Renders nothing for an active, provisioned disk. */
function DiskState({ disk }: { disk: DiskOut }) {
  const { formatDaysLeft } = useFormat();
  const { t } = useTranslation();
  const { data: policies } = usePolicies();
  const graceDays = policies?.disk_grace_days;
  const frozenDays = policies?.disk_frozen_days;
  const provisioning = !disk.provisioned && disk.status !== "deleting";
  if (disk.status === "active" && !provisioning) return null;
  const countdown =
    disk.status === "grace" ? (
      <Typography.Text type="warning">
        {t("storage.graceLine", {
          left: (graceDays == null ? null : formatDaysLeft(disk.grace_started_at, graceDays)) ?? "—",
        })}
      </Typography.Text>
    ) : disk.status === "frozen" ? (
      <Typography.Text type="danger">
        {t("storage.frozenLine", {
          left: (frozenDays == null ? null : formatDaysLeft(disk.frozen_started_at, frozenDays)) ?? "—",
        })}
      </Typography.Text>
    ) : null;
  return (
    <Space size={space.xs} wrap>
      {disk.status !== "active" && !countdown && <StatusTag map={diskStatusMap} value={disk.status} variant="badge" />}
      {countdown}
      {provisioning && (
        <Tag color="gold" style={{ marginInlineEnd: 0 }}>
          {t("storage.provisioning")}
        </Tag>
      )}
    </Space>
  );
}

function DiskName({ disk }: { disk: DiskOut }) {
  return (
    <Space orientation="vertical" size={0}>
      <Typography.Text strong>{disk.name}</Typography.Text>
      <DiskState disk={disk} />
    </Space>
  );
}

function DiskCost({ disk }: { disk: DiskOut }) {
  const { t } = useTranslation();
  const { formatMoney, formatPrice, minorUnits } = useFormat();
  return (
    <Space orientation="vertical" size={0}>
      <span>
        {t("common.dailyApprox", {
          amount: formatMoney(diskDailyEstimate(disk.price_gb_month, disk.size_gb, minorUnits === 0 ? 0 : 2)),
        })}
      </span>
      <Typography.Text type="secondary" style={{ fontSize: fontSize.caption }}>
        {t("common.gbMonthPrice", { price: formatPrice(disk.price_gb_month) })}
      </Typography.Text>
    </Space>
  );
}

function DiskActions({
  disk,
  onExpand,
  onMove,
  onDelete,
}: {
  disk: DiskOut;
  onExpand: () => void;
  onMove: () => void;
  onDelete: () => void;
}) {
  const { t } = useTranslation();
  const users = disk.mounted_by ?? [];
  const deleteReason =
    disk.status === "deleting"
      ? t("storage.deletingLabel")
      : users.length > 0
        ? t("storage.deleteNeedsStopped", { names: users.map((u) => u.name).join(", ") })
        : undefined;
  return (
    <Space wrap>
      <GatedButton
        size="small"
        reason={disk.status === "active" ? undefined : t("storage.expandNeedsActive")}
        onClick={onExpand}
      >
        {t("storage.expand")}
      </GatedButton>
      <GatedButton
        size="small"
        reason={disk.status === "deleting" ? t("storage.deletingLabel") : undefined}
        onClick={onMove}
      >
        {t("storage.changePath")}
      </GatedButton>
      <GatedButton size="small" danger reason={deleteReason} onClick={onDelete}>
        {t("storage.delete")}
      </GatedButton>
    </Space>
  );
}

/** Why a mount path cannot be used (the API's disks.mountPathInvalid / mountPathTaken), checked before submit. */
function useMountPathError(path: string, disks: DiskOut[], selfUuid: string | null): string | null {
  const { t } = useTranslation();
  if (!isValidMountPath(path)) return t("storage.mountPathInvalid");
  if (disks.some((d) => d.uuid !== selfUuid && d.mount_path === path)) return t("storage.mountPathTaken", { path });
  return null;
}

type AddMode = "expand" | "new";

/** "Add storage": with a /data disk the user picks between expanding it (default) and a new disk; without one the form creates a disk directly. */
export function AddStorageModal({ open, disks, onClose }: { open: boolean; disks: DiskOut[]; onClose: () => void }) {
  const { t } = useTranslation();
  const { message } = App.useApp();
  const { data: policies } = usePolicies();
  const { missing: unverified } = useRealName();
  const dataDisk = disks.find((d) => d.mount_path === DEFAULT_MOUNT_PATH) ?? null;
  const [mode, setMode] = useState<AddMode>(dataDisk ? "expand" : "new");
  const [targetGb, setTargetGb] = useState((dataDisk?.size_gb ?? 0) + EXPAND_DEFAULT_STEP_GB);
  const [name, setName] = useState("");
  const [sizeGb, setSizeGb] = useState<number>();
  const [path, setPath] = useState(() => suggestMountPath(disks.map((d) => d.mount_path)));
  const [seq, setSeq] = useState(0);
  const sizeValue = sizeGb ?? policies?.disk_min_gb ?? 100;
  const newPathError = useMountPathError(path.trim(), disks, null);
  const pathError = mode === "new" ? newPathError : null;
  const create = useCreateDisk({
    onSuccess: () => {
      message.success(t("storage.created"));
      setSeq((s) => s + 1);
      onClose();
    },
  });
  const update = useUpdateDisk({
    onSuccess: () => {
      message.success(t("storage.expanded"));
      onClose();
    },
  });
  const expandReason = dataDisk && dataDisk.status !== "active" ? t("storage.expandNeedsActive") : undefined;
  const submit = () => {
    if (mode === "expand" && dataDisk) {
      update.mutate({ uuid: dataDisk.uuid, body: { size_gb: targetGb } });
      return;
    }
    if (unverified || pathError) return;
    const trimmed = name.trim();
    create.mutate({
      body: { name: trimmed || defaultDiskName(), size_gb: sizeValue, mount_path: path.trim() },
      idempotencyKey: idemKeyOf("disk", [seq, trimmed, sizeValue, path.trim()]),
    });
  };
  const okDisabled =
    mode === "expand"
      ? Boolean(expandReason) || !dataDisk || targetGb <= dataDisk.size_gb
      : unverified || Boolean(pathError);
  return (
    <Modal
      title={t("storage.addModalTitle")}
      open={open}
      onCancel={onClose}
      onOk={submit}
      okText={
        mode === "expand" ? t("storage.confirmExpandTo", { size: formatSizeGb(targetGb) }) : t("storage.confirmCreate")
      }
      okButtonProps={{ disabled: okDisabled }}
      confirmLoading={create.isPending || update.isPending}
      width={640}
      destroyOnHidden
    >
      <Space orientation="vertical" size={space.md} style={{ width: "100%" }}>
        {dataDisk && (
          <OptionTileGroup<AddMode>
            label={t("storage.addModalTitle")}
            hideLabel
            columns={2}
            size="sm"
            value={mode}
            onChange={setMode}
            options={[
              {
                value: "expand",
                title: t("storage.addExpand", { path: DEFAULT_MOUNT_PATH }),
                description: t("storage.addExpandDesc", { name: dataDisk.name, size: formatSizeGb(dataDisk.size_gb) }),
                reason: expandReason,
              },
              { value: "new", title: t("storage.addNew") },
            ]}
          />
        )}
        {mode === "expand" && dataDisk && policies && (
          <>
            <DiskSizeField
              value={targetGb}
              onChange={setTargetGb}
              min={policies.disk_min_gb}
              max={policies.disk_max_gb}
              baseline={dataDisk.size_gb}
              priceGbMonth={dataDisk.price_gb_month}
              ariaLabel={t("create.diskSizeAria")}
            />
            <Typography.Text type="secondary" style={{ fontSize: fontSize.caption }}>
              {t("storage.expandOnline")}
            </Typography.Text>
          </>
        )}
        {mode === "new" && (
          <>
            <RealNameNotice />
            <Field label={t("storage.nameLabel")}>
              <Input
                maxLength={64}
                aria-label={t("storage.nameLabel")}
                placeholder={t("create.namePlaceholder")}
                value={name}
                onChange={(e) => setName(e.target.value)}
              />
            </Field>
            <Field label={t("storage.mountPathLabel")} error={pathError}>
              <Input
                maxLength={70}
                aria-label={t("storage.mountPathLabel")}
                value={path}
                onChange={(e) => setPath(e.target.value)}
                onPressEnter={submit}
                className="mono"
              />
            </Field>
            <Field label={t("storage.sizeLabel")}>
              <DiskSizeField
                value={sizeValue}
                onChange={setSizeGb}
                min={policies?.disk_min_gb}
                max={policies?.disk_max_gb}
                priceGbMonth={policies?.disk_price_gb_month}
                ariaLabel={t("create.diskSizeAria")}
              />
            </Field>
            <Typography.Text type="secondary" style={{ fontSize: fontSize.caption }}>
              {t("storage.newDiskNextStart")}
            </Typography.Text>
          </>
        )}
      </Space>
    </Modal>
  );
}

function MountPathModal({ disk, disks, onClose }: { disk: DiskOut | null; disks: DiskOut[]; onClose: () => void }) {
  const { t } = useTranslation();
  const { message } = App.useApp();
  const [path, setPath] = useState(disk?.mount_path ?? "");
  const error = useMountPathError(path.trim(), disks, disk?.uuid ?? null);
  const update = useUpdateDisk({
    onSuccess: () => {
      message.success(t("storage.pathChanged"));
      onClose();
    },
  });
  return (
    <Modal
      title={t("storage.changePathTitle", { name: disk?.name ?? "" })}
      open={Boolean(disk)}
      onCancel={onClose}
      onOk={() => disk && !error && update.mutate({ uuid: disk.uuid, body: { mount_path: path.trim() } })}
      okButtonProps={{ disabled: Boolean(error) || path.trim() === disk?.mount_path }}
      confirmLoading={update.isPending}
      destroyOnHidden
    >
      <Field label={t("storage.mountPathLabel")} error={error} hint={t("storage.pathNextStart")}>
        <Input
          maxLength={70}
          aria-label={t("storage.mountPathLabel")}
          value={path}
          onChange={(e) => setPath(e.target.value)}
          className="mono"
        />
      </Field>
    </Modal>
  );
}

function StoragePage() {
  const { t } = useTranslation();
  const { message } = App.useApp();
  const screens = Grid.useBreakpoint();
  const auto = useAutoRefresh(POLL.steady);
  const {
    data: disksData,
    isLoading,
    isError,
    refetch,
    isRefetching,
    dataUpdatedAt,
  } = useDisks({
    refetchInterval: auto.refetchInterval,
  });
  const disks = liveDisks(disksData);
  const { data: policies } = usePolicies();
  const [addOpen, setAddOpen] = useState(false);
  const [expandTarget, setExpandTarget] = useState<DiskOut | null>(null);
  const [pathTarget, setPathTarget] = useState<DiskOut | null>(null);
  const [deleteTarget, setDeleteTarget] = useState<DiskOut | null>(null);
  const [newSize, setNewSize] = useState(100);

  const expand = useUpdateDisk({
    onSuccess: () => {
      message.success(t("storage.expanded"));
      setExpandTarget(null);
    },
  });
  const actionsOf = (disk: DiskOut) => (
    <DiskActions
      disk={disk}
      onExpand={() => {
        setNewSize(disk.size_gb + EXPAND_DEFAULT_STEP_GB);
        setExpandTarget(disk);
      }}
      onMove={() => setPathTarget(disk)}
      onDelete={() => setDeleteTarget(disk)}
    />
  );
  const usageOf = (disk: DiskOut) => (
    <UsageCell usedBytes={disk.bytes_used} sizeGb={disk.size_gb} checkedAt={disk.usage_checked_at} />
  );

  return (
    <PageContainer
      title={t("storage.title")}
      extra={
        <>
          <HelpLink topic="data">{t("storage.help")}</HelpLink>
          <Button type="primary" onClick={() => setAddOpen(true)}>
            {t("storage.addStorage")}
          </Button>
        </>
      }
      freshness={{
        updatedAt: dataUpdatedAt,
        intervalMs: auto.intervalMs,
        paused: auto.paused,
        onTogglePause: auto.toggle,
        onRefresh: () => void refetch(),
        refreshing: isRefetching,
      }}
    >
      {isError ? (
        <Card>
          <TableErrorEmpty isError onRetry={() => void refetch()} />
        </Card>
      ) : disks.length === 0 && !isLoading ? (
        <Card>
          <EmptyState
            scene="disk"
            description={t("storage.empty")}
            action={
              <Button type="primary" onClick={() => setAddOpen(true)}>
                {t("storage.createFirst")}
              </Button>
            }
          />
        </Card>
      ) : screens.md ? (
        <Card>
          <Table<DiskOut>
            rowKey="uuid"
            loading={isLoading}
            locale={{ emptyText: <Skeleton active title={false} paragraph={{ rows: 3 }} /> }}
            pagination={false}
            dataSource={disks}
            columns={[
              { title: t("storage.nameLabel"), render: (_, r) => <DiskName disk={r} /> },
              {
                title: t("storage.colMountPath"),
                render: (_, r) => <Typography.Text code>{r.mount_path}</Typography.Text>,
              },
              { title: t("storage.colUsage"), render: (_, r) => usageOf(r) },
              { title: t("storage.colBilling"), render: (_, r) => <DiskCost disk={r} /> },
              { title: t("storage.colActions"), render: (_, r) => actionsOf(r) },
            ]}
          />
        </Card>
      ) : isLoading ? (
        <Card>
          <Skeleton active title={false} paragraph={{ rows: 3 }} />
        </Card>
      ) : (
        <Space orientation="vertical" size={space.md} style={{ width: "100%" }}>
          {disks.map((d) => (
            <Card key={d.uuid} size="small" data-row-key={d.uuid}>
              <Space orientation="vertical" size={space.sm} style={{ width: "100%" }}>
                <div style={{ display: "flex", justifyContent: "space-between", gap: space.sm, flexWrap: "wrap" }}>
                  <DiskName disk={d} />
                  <Typography.Text code>{d.mount_path}</Typography.Text>
                </div>
                {usageOf(d)}
                <DiskCost disk={d} />
                {actionsOf(d)}
              </Space>
            </Card>
          ))}
        </Space>
      )}

      {addOpen && <AddStorageModal open={addOpen} disks={disks} onClose={() => setAddOpen(false)} />}
      {pathTarget && <MountPathModal disk={pathTarget} disks={disks} onClose={() => setPathTarget(null)} />}

      <Drawer
        title={t("storage.expandDrawerTitle", { name: expandTarget?.name ?? "" })}
        open={Boolean(expandTarget)}
        onClose={() => setExpandTarget(null)}
        size={drawerWidth.md}
        footer={
          <Space style={{ width: "100%", justifyContent: "flex-end" }}>
            <Button onClick={() => setExpandTarget(null)}>{t("create.cancel")}</Button>
            <Button
              type="primary"
              loading={expand.isPending}
              disabled={!expandTarget || newSize <= expandTarget.size_gb}
              onClick={() => expandTarget && expand.mutate({ uuid: expandTarget.uuid, body: { size_gb: newSize } })}
            >
              {t("storage.confirmExpandTo", { size: formatSizeGb(newSize) })}
            </Button>
          </Space>
        }
      >
        {expandTarget && policies && (
          <Space orientation="vertical" size={space.md} style={{ width: "100%" }}>
            <DiskSizeField
              value={newSize}
              onChange={setNewSize}
              min={policies.disk_min_gb}
              max={policies.disk_max_gb}
              baseline={expandTarget.size_gb}
              priceGbMonth={expandTarget.price_gb_month}
              ariaLabel={t("create.diskSizeAria")}
            />
            <Typography.Text type="secondary" style={{ fontSize: fontSize.caption }}>
              {t("storage.expandOnline")}
            </Typography.Text>
          </Space>
        )}
      </Drawer>
      <DeleteDiskModal disk={deleteTarget} onClose={() => setDeleteTarget(null)} />
    </PageContainer>
  );
}

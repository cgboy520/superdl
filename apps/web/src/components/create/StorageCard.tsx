/** Data-disk row of the order forms: the disks and tenant storage the new workload mounts and, while no disk sits at /data, the option to create one on submit. */

import type { DiskOut } from "@superdl/api-client";
import { formatSizeGb, space } from "@superdl/ui";
import { ChipRow, DataErrorAlert, DiskSizeField } from "@superdl/ui/components";
import { Space, Tag, Typography } from "antd";
import { useTranslation } from "react-i18next";

import { useDisks, useMyOrg, useOrgMounts, usePolicies } from "../../api/queries";
import { DEFAULT_MOUNT_PATH } from "../../lib/disks";

export type DiskMode = "none" | "new";

const MOUNTED = new Set(["active", "grace"]);

export const mountedDisks = (disks: DiskOut[] | undefined) => (disks ?? []).filter((d) => MOUNTED.has(d.status));
/** Whether a disk (in any state but deleted) already holds /data: then the form offers no new one there. */
export const hasDataDisk = (disks: DiskOut[] | undefined) =>
  (disks ?? []).some((d) => d.mount_path === DEFAULT_MOUNT_PATH && d.status !== "deleted");

function MountLine({ path, children }: { path: string; children: React.ReactNode }) {
  return (
    <div style={{ display: "flex", gap: space.sm, alignItems: "baseline", flexWrap: "wrap", lineHeight: "32px" }}>
      <Typography.Text code>{path}</Typography.Text>
      <span>{children}</span>
    </div>
  );
}

export function DataDiskField({
  mode,
  onModeChange,
  newGb,
  onNewGbChange,
}: {
  mode: DiskMode;
  onModeChange: (mode: DiskMode) => void;
  newGb: number;
  onNewGbChange: (gb: number) => void;
}) {
  const { t } = useTranslation();
  const disksQ = useDisks();
  const { data: policies } = usePolicies();
  const { data: org } = useMyOrg();
  const { data: orgMounts } = useOrgMounts({ enabled: Boolean(org?.org) });
  if (disksQ.isError) return <DataErrorAlert onRetry={() => void disksQ.refetch()} />;
  const disks = (disksQ.data ?? [])
    .filter((d) => MOUNTED.has(d.status) || d.status === "frozen")
    .sort((a, b) => a.mount_path.localeCompare(b.mount_path));
  const readyOrgMounts = (orgMounts ?? []).filter((m) => m.enabled && m.status === "ready");
  const canCreate = !hasDataDisk(disksQ.data);
  return (
    <Space orientation="vertical" size={space.sm} style={{ width: "100%" }}>
      {disks.map((d) => (
        <MountLine key={d.uuid} path={d.mount_path}>
          {t("create.storageDataDisk", { name: d.name, size: formatSizeGb(d.size_gb) })}
          {d.status === "grace" && (
            <Tag color="orange" style={{ marginInlineStart: space.xs }} variant="filled">
              {t("create.storageReadOnly")}
            </Tag>
          )}
          {d.status === "frozen" && (
            <Tag color="red" style={{ marginInlineStart: space.xs }} variant="filled">
              {t("create.storageFrozen")}
            </Tag>
          )}
        </MountLine>
      ))}
      {readyOrgMounts.map((m) => (
        <MountLine key={m.uuid} path={m.mount_path}>
          {t("create.storageOrgMount")}
          {m.read_only && (
            <Tag style={{ marginInlineStart: space.xs }} variant="filled">
              {t("create.storageReadOnly")}
            </Tag>
          )}
        </MountLine>
      ))}
      {canCreate && (
        <ChipRow<DiskMode>
          hideLabel
          label={t("create.diskRow")}
          value={mode}
          onChange={onModeChange}
          options={[
            { value: "none", label: t("create.diskNone") },
            { value: "new", label: t("create.diskNew") },
          ]}
        />
      )}
      {canCreate && mode === "new" && (
        <div style={{ display: "flex", gap: space.md, alignItems: "flex-start" }}>
          <Typography.Text code style={{ flexShrink: 0, marginTop: 5 }}>
            {DEFAULT_MOUNT_PATH}
          </Typography.Text>
          <div style={{ flex: 1, minWidth: 0 }}>
            <DiskSizeField
              value={newGb}
              onChange={onNewGbChange}
              min={policies?.disk_min_gb}
              max={policies?.disk_max_gb}
              priceGbMonth={policies?.disk_price_gb_month}
              ariaLabel={t("create.diskSizeAria")}
            />
          </div>
        </div>
      )}
    </Space>
  );
}

/** What the instance mounts and how full it is: the instance disk at /root, the data disks snapshotted at its last start (disks added or moved since mount at the next start) and the tenant's storage under /mnt/org. */

import type { InstanceOut } from "@superdl/api-client";
import { fontSize, space } from "@superdl/ui";
import { Link } from "@tanstack/react-router";
import { Card, Skeleton, Typography, theme } from "antd";
import { useTranslation } from "react-i18next";

import { useDisks, useMyOrg, useOrgMounts } from "../../api/queries";
import { UsageCell } from "../storage/UsageCell";

interface Row {
  key: string;
  path: string;
  what: string;
  size: number | null;
  used: number | null | undefined;
  note: string | null;
}

export function InstanceStorageCard({ instance }: { instance: InstanceOut }) {
  const { t } = useTranslation();
  const { token } = theme.useToken();
  const disksQ = useDisks();
  const { data: org } = useMyOrg();
  const { data: mounts } = useOrgMounts({ enabled: Boolean(org?.org) });
  const snapshot = new Set(instance.data_disk_ids ?? []);
  const disks = (disksQ.data ?? []).filter((d) => d.status !== "deleted" && d.status !== "deleting");
  const systemGb = Number(instance.spec.disk_gb ?? 0);
  const rows: Row[] = [
    {
      key: "system",
      path: "/root",
      what: t("instances.storage.systemDisk"),
      size: systemGb || null,
      used: instance.system_disk_bytes_used,
      note: t("instances.storage.systemNote"),
    },
    ...disks.map((d) => ({
      key: d.uuid,
      path: d.mount_path,
      what: t("instances.storage.dataDisk", { name: d.name }),
      size: d.size_gb,
      used: d.bytes_used,
      note: !snapshot.has(d.id)
        ? t("instances.storage.nextStart")
        : d.status === "grace"
          ? t("instances.storage.readOnlyGrace")
          : d.status === "frozen"
            ? t("instances.storage.frozen")
            : null,
    })),
    ...(mounts ?? [])
      .filter((m) => m.enabled && m.status === "ready")
      .map((m) => ({
        key: m.uuid,
        path: m.mount_path,
        what: t("instances.storage.orgMount"),
        size: null,
        used: undefined,
        note: m.read_only ? t("instances.storage.readOnly") : null,
      })),
  ];
  return (
    <Card
      size="small"
      title={t("instances.tabStorage")}
      extra={<Link to="/storage">{t("instances.storage.manage")}</Link>}
    >
      {disksQ.isLoading ? (
        <Skeleton active title={false} paragraph={{ rows: 2 }} />
      ) : (
        <ul style={{ listStyle: "none", margin: 0, padding: 0 }}>
          {rows.map((r, i) => (
            <li
              key={r.key}
              style={{
                display: "flex",
                flexWrap: "wrap",
                alignItems: "center",
                gap: `${space.xs}px ${space.lg}px`,
                paddingBlock: space.sm,
                borderTop: i > 0 ? `1px solid ${token.colorBorderSecondary}` : undefined,
              }}
            >
              <span style={{ flex: "1 1 220px", minWidth: 0, display: "flex", gap: space.md }}>
                <span style={{ flex: "0 0 120px" }}>
                  <Typography.Text code>{r.path}</Typography.Text>
                </span>
                <span style={{ minWidth: 0 }}>
                  <div>{r.what}</div>
                  {r.note && (
                    <Typography.Text type="secondary" style={{ fontSize: fontSize.caption }}>
                      {r.note}
                    </Typography.Text>
                  )}
                </span>
              </span>
              {r.size != null && (
                <span style={{ flex: "0 1 220px" }}>
                  <UsageCell usedBytes={r.used} sizeGb={r.size} />
                </span>
              )}
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}

/** Nodes being added: one line while enrollments are in progress or recently failed, expanding to the list. */

import { useQueryClient } from "@tanstack/react-query";
import { Button, Collapse, Modal, Space, Table, Typography } from "antd";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import { fontSize, space, tierMap, useFormat } from "@superdl/ui";
import { Mono, StatusTag } from "@superdl/ui/components";

import {
  adminKeys,
  type EnrollmentCommandOut,
  type EnrollmentRow,
  useEnrollments,
  useRegenerateEnrollment,
  useRevokeEnrollment,
} from "../../api";
import { ActionButton } from "../../components/ActionButton";
import { CommandPanel, EnrollStatus } from "./-AddNodeModal";

const JOINING_STATUSES: readonly string[] = ["pending", "installing", "rebooting", "joining"];
/** States that take a new install command and are listed here. */
const REGENERATABLE_STATUSES: readonly string[] = ["pending", "failed"];
/** A failed enrollment stays listed this long after its last report. */
const FAILED_SHOWN_MS = 7 * 86_400_000;

type EnrollFacts = Pick<EnrollmentRow, "status" | "last_report_at" | "created_at">;

export function isJoining(row: Pick<EnrollmentRow, "status">): boolean {
  return JOINING_STATUSES.includes(row.status);
}

/** Enrollments worth the operator's attention: those in progress, and failures that are still recent. */
export function shownEnrollments<T extends EnrollFacts>(rows: readonly T[], now: number = Date.now()): T[] {
  return rows.filter((r) => {
    if (isJoining(r)) return true;
    if (r.status !== "failed") return false;
    return now - Date.parse(r.last_report_at ?? r.created_at) <= FAILED_SHOWN_MS;
  });
}

export function EnrollmentsCard({ writable }: { writable: boolean }) {
  const { t } = useTranslation(["admin", "shared"]);
  const { formatAgo } = useFormat();
  const qc = useQueryClient();
  const { data } = useEnrollments({ active: true, refetchInterval: 5_000 });
  const rows = shownEnrollments(data ?? []);
  const joining = rows.filter(isJoining).length;
  const failed = rows.length - joining;
  const [command, setCommand] = useState<EnrollmentCommandOut | null>(null);
  const regenerate = useRegenerateEnrollment();
  const revoke = useRevokeEnrollment();
  const refresh = () => void qc.invalidateQueries({ queryKey: adminKeys.enrollments });
  const gate = writable ? undefined : t("common.opsOnly");

  if (rows.length === 0 && command === null) return null;
  const summary =
    joining > 0 && failed > 0
      ? t("nodes.joiningAndFailed", { joining, failed })
      : failed > 0
        ? t("nodes.joinFailed", { count: failed })
        : t("nodes.joining", { count: joining });

  return (
    <>
      {rows.length > 0 && (
        <Collapse
          size="small"
          style={{ marginBottom: space.lg }}
          items={[
            {
              key: "enrollments",
              label: summary,
              children: (
                <Table<EnrollmentRow>
                  size="small"
                  rowKey="id"
                  dataSource={rows}
                  pagination={false}
                  columns={[
                    {
                      title: t("nodes.colHostname"),
                      render: (_, r) => (
                        <Space orientation="vertical" size={0}>
                          <Mono>{r.node_name ?? r.hostname ?? `#${r.id}`}</Mono>
                          {r.note && (
                            <Typography.Text type="secondary" style={{ fontSize: fontSize.caption }}>
                              {r.note}
                            </Typography.Text>
                          )}
                        </Space>
                      ),
                    },
                    {
                      title: t("nodes.colType"),
                      dataIndex: "tier",
                      width: 100,
                      render: (v: string) => <StatusTag map={tierMap} value={v} />,
                    },
                    { title: t("nodes.colProgress"), render: (_, r) => <EnrollStatus row={r} /> },
                    {
                      title: t("nodes.colReported"),
                      dataIndex: "last_report_at",
                      width: 120,
                      render: (v: string | null) => (v ? formatAgo(v) : "—"),
                    },
                    {
                      title: t("nodes.colActions"),
                      width: 170,
                      render: (_, r) => (
                        <Space size={space.sm}>
                          {REGENERATABLE_STATUSES.includes(r.status) && (
                            <ActionButton
                              label={t("nodes.regenerate")}
                              title={t("nodes.regenerate")}
                              disabledReason={gate}
                              onSubmit={async () => {
                                setCommand(await regenerate.mutateAsync({ enrollmentId: r.id, data: {} }));
                                refresh();
                              }}
                            />
                          )}
                          {(isJoining(r) || r.status === "failed") && (
                            <ActionButton
                              label={isJoining(r) ? t("nodes.revoke") : t("nodes.dismiss")}
                              title={isJoining(r) ? t("nodes.revoke") : t("nodes.dismiss")}
                              disabledReason={gate}
                              onSubmit={async () => {
                                await revoke.mutateAsync({ enrollmentId: r.id });
                                refresh();
                              }}
                            />
                          )}
                        </Space>
                      ),
                    },
                  ]}
                />
              ),
            },
          ]}
        />
      )}
      <Modal
        title={t("nodes.addNode")}
        open={command !== null}
        onCancel={() => setCommand(null)}
        width="min(640px, 100vw)"
        footer={
          <Button type="primary" onClick={() => setCommand(null)}>
            {t("nodes.done")}
          </Button>
        }
      >
        {command && <CommandPanel result={command} />}
      </Modal>
    </>
  );
}

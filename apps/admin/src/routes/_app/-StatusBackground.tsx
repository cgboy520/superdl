/** Background tasks: one summary line; processes, scheduled jobs, the queue and failed tasks unfold below it. */

import { fontSize, formatDateTime, healthStateMap, space, useFormat } from "@superdl/ui";
import { CopyField, EmptyValue, KeyValue, StatusTag } from "@superdl/ui/components";
import { useQueryClient } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { Button, Card, Collapse, Modal, Space, Table, Typography } from "antd";
import type { TableColumnsType } from "antd";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import {
  adminKeys,
  type DeadTaskRow,
  type HealthCheck,
  type OutboxType,
  type ScheduledJob,
  type WorkerComponent,
  useDeadTasks,
  useDiscardDeadTask,
  useOutboxSummary,
  useRetryDeadTask,
  useWorkers,
} from "../../api";
import { ActionButton } from "../../components/ActionButton";
import { HelpLink } from "../../components/HelpLink";
import { links, targetLink } from "../../lib/links";
import { useOps } from "../../lib/ops";
import { CheckLine } from "./-StatusChecks";
import {
  BACKGROUND_ANCHOR,
  busyTypes,
  jobHealth,
  listedChecks,
  processCounts,
  processQueue,
  queueHealth,
  sortByState,
  workerHealth,
} from "./-statusModel";

type LooseT = (key: string, options?: Record<string, unknown>) => string;

function ProcessTable({ components, types }: { components: WorkerComponent[]; types: OutboxType[] }) {
  const { t } = useTranslation();
  const { formatAgo, formatDuration } = useFormat();
  const ops = useOps();
  const columns: TableColumnsType<WorkerComponent> = [
    { title: t("status.bg.colProcess"), render: (_, w) => ops.label("process", w.component) },
    {
      title: t("status.bg.colState"),
      width: 120,
      render: (_, w) => <StatusTag map={healthStateMap} value={workerHealth(w.state)} variant="text" icon />,
    },
    {
      title: t("status.bg.colBeat"),
      width: 140,
      render: (_, w) => (w.last_seen_at ? formatAgo(w.last_seen_at) : <EmptyValue />),
    },
    {
      title: t("status.bg.colPending"),
      width: 100,
      align: "right",
      render: (_, w) => (w.role === "worker" ? processQueue(w.component, types).pending : <EmptyValue />),
    },
    {
      title: t("status.bg.colOldest"),
      width: 120,
      align: "right",
      render: (_, w) => {
        const { oldest } = processQueue(w.component, types);
        return oldest > 0 ? formatDuration(oldest) : <EmptyValue />;
      },
    },
  ];
  return <Table size="small" rowKey="component" pagination={false} dataSource={components} columns={columns} />;
}

function JobTable({ jobs }: { jobs: ScheduledJob[] }) {
  const { t } = useTranslation();
  const { formatAgo, formatDuration } = useFormat();
  const ops = useOps();
  const columns: TableColumnsType<ScheduledJob> = [
    { title: t("status.bg.colJob"), render: (_, j) => ops.label("job", j.job_id) },
    {
      title: t("status.bg.colState"),
      width: 120,
      render: (_, j) => <StatusTag map={healthStateMap} value={jobHealth(j.state)} variant="text" icon />,
    },
    { title: t("status.bg.colEvery"), width: 110, render: (_, j) => formatDuration(j.period_seconds) },
    {
      title: t("status.bg.colLastOk"),
      width: 140,
      render: (_, j) => (j.last_success_at ? formatAgo(j.last_success_at) : <EmptyValue />),
    },
    {
      title: t("status.bg.colError"),
      render: (_, j) =>
        j.state !== "ok" && j.last_error ? (
          <Typography.Text type="secondary" ellipsis={{ tooltip: j.last_error }} style={{ maxWidth: 320 }}>
            {j.last_error_type ?? j.last_error}
          </Typography.Text>
        ) : (
          <EmptyValue />
        ),
    },
  ];
  return <Table size="small" rowKey="job_id" pagination={false} dataSource={sortByState(jobs)} columns={columns} />;
}

function QueueTable({ types }: { types: OutboxType[] }) {
  const { t } = useTranslation();
  const { formatDuration } = useFormat();
  const ops = useOps();
  const rows = busyTypes(types);
  if (rows.length === 0) return <Typography.Text type="secondary">{t("status.bg.queueEmpty")}</Typography.Text>;
  const count = (title: string, key: "pending" | "running" | "retrying" | "dead") => ({
    title,
    dataIndex: key,
    width: 90,
    align: "right" as const,
  });
  const columns: TableColumnsType<OutboxType> = [
    { title: t("status.bg.colTask"), render: (_, q) => ops.label("task", q.type) },
    {
      title: t("status.bg.colState"),
      width: 120,
      render: (_, q) => <StatusTag map={healthStateMap} value={queueHealth(q.state)} variant="text" icon />,
    },
    count(t("status.bg.colPending"), "pending"),
    count(t("status.bg.colRunning"), "running"),
    count(t("status.bg.colRetrying"), "retrying"),
    count(t("status.bg.colDead"), "dead"),
    {
      title: t("status.bg.colOldest"),
      width: 120,
      align: "right",
      render: (_, q) =>
        q.oldest_pending_age_seconds > 0 ? formatDuration(q.oldest_pending_age_seconds) : <EmptyValue />,
    },
  ];
  return <Table size="small" rowKey="type" pagination={false} dataSource={rows} columns={columns} />;
}

/** Raw content of a failed task, for whoever digs into it. */
function TaskDetail({ task, onClose }: { task: DeadTaskRow | null; onClose: () => void }) {
  const { t } = useTranslation();
  const ops = useOps();
  return (
    <Modal
      open={task !== null}
      onCancel={onClose}
      footer={null}
      width={720}
      title={task ? ops.label("task", task.type) : ""}
    >
      {task && (
        <KeyValue
          layout="vertical"
          items={[
            { label: t("status.bg.diag.taskId"), value: String(task.id), mono: true },
            { label: t("status.bg.diag.type"), value: task.type, mono: true },
            {
              label: t("status.bg.diag.requestId"),
              value: task.request_id ? (
                <Space size={space.md}>
                  <CopyField value={task.request_id} />
                  <Link {...links.runtimeLogs({ request_id: task.request_id })}>{t("status.bg.relatedLogs")}</Link>
                </Space>
              ) : null,
            },
            {
              label: t("status.bg.diag.lastError"),
              value: task.last_error ? <CopyField value={task.last_error} code block /> : null,
            },
            {
              label: t("status.bg.diag.payload"),
              value: <CopyField value={JSON.stringify(task.payload, null, 2)} code block />,
            },
          ]}
        />
      )}
    </Modal>
  );
}

function FailedTasks({ tasks, writable }: { tasks: DeadTaskRow[]; writable: boolean }) {
  const { t, i18n } = useTranslation();
  const loose = t as unknown as LooseT;
  const ops = useOps();
  const qc = useQueryClient();
  const retry = useRetryDeadTask();
  const discard = useDiscardDeadTask();
  const [detail, setDetail] = useState<DeadTaskRow | null>(null);
  const changed = () => {
    void qc.invalidateQueries({ queryKey: adminKeys.outbox });
    void qc.invalidateQueries({ queryKey: adminKeys.health });
  };
  const gate = writable ? undefined : t("common.opsOnly");
  const subject = (task: DeadTaskRow) => {
    if (!task.subject) return <EmptyValue />;
    const { kind, id } = task.subject;
    const key = `status.bg.subject.${kind}`;
    const text = `${i18n.exists(key) ? loose(key) : kind} ${id}`;
    const link = kind === "node" || kind === "user" ? targetLink(kind, id) : null;
    return link ? <Link {...link}>{text}</Link> : text;
  };
  const columns: TableColumnsType<DeadTaskRow> = [
    { title: t("status.bg.colTask"), render: (_, task) => ops.label("task", task.type) },
    { title: t("status.bg.colObject"), width: 180, render: (_, task) => subject(task) },
    {
      title: t("status.bg.colError"),
      render: (_, task) => (
        <Space orientation="vertical" size={0}>
          <span>{loose(`status.bg.errorKind.${task.error_kind ?? "exception"}`)}</span>
          {task.error_summary && (
            <Typography.Text
              type="secondary"
              ellipsis={{ tooltip: task.error_summary }}
              style={{ fontSize: fontSize.caption, maxWidth: 360 }}
            >
              {task.error_summary}
            </Typography.Text>
          )}
        </Space>
      ),
    },
    { title: t("status.bg.colTime"), width: 160, render: (_, task) => formatDateTime(task.updated_at) },
    {
      title: t("status.bg.colActions"),
      width: 200,
      render: (_, task) => (
        <Space size={space.sm}>
          <ActionButton
            label={t("status.bg.retry")}
            title={t("status.bg.retry")}
            disabledReason={gate}
            onSubmit={async () => {
              await retry.mutateAsync({ taskId: task.id });
              changed();
            }}
          />
          <ActionButton
            label={t("status.bg.discard")}
            title={t("status.bg.discard")}
            mode="confirm"
            danger
            triggerDanger={false}
            consequence={t("status.bg.discardConsequence")}
            target={ops.label("task", task.type)}
            disabledReason={gate}
            onSubmit={async () => {
              await discard.mutateAsync({ taskId: task.id });
              changed();
            }}
          />
          <Button type="link" size="small" style={{ paddingInline: 0 }} onClick={() => setDetail(task)}>
            {t("common.details")}
          </Button>
        </Space>
      ),
    },
  ];
  return (
    <>
      <Table
        size="small"
        rowKey="id"
        pagination={tasks.length > 20 ? { pageSize: 20, showSizeChanger: false } : false}
        dataSource={tasks}
        columns={columns}
        locale={{ emptyText: t("status.bg.noFailed") }}
      />
      <TaskDetail task={detail} onClose={() => setDetail(null)} />
    </>
  );
}

export function StatusBackground({
  checks,
  loading,
  canReadOps,
  writable,
}: {
  checks: readonly HealthCheck[];
  loading: boolean;
  /** Processes, queue and failed tasks are readable by ops, super admin and read-only. */
  canReadOps: boolean;
  writable: boolean;
}) {
  const { t } = useTranslation();
  const workersQ = useWorkers({ enabled: canReadOps });
  const outboxQ = useOutboxSummary({ enabled: canReadOps });
  const deadQ = useDeadTasks({ enabled: canReadOps });
  const { alive, total } = processCounts(checks);
  const listed = listedChecks(checks);
  const jobs = workersQ.data?.jobs ?? [];
  const badJobs = jobs.filter((j) => j.state !== "ok").length;
  const dead = deadQ.data ?? [];
  const types = outboxQ.data?.types ?? [];
  const summary = [
    alive === total ? t("status.bg.processesOk", { count: total }) : t("status.bg.processes", { alive, total }),
    outboxQ.data ? t("status.bg.queueLine", { count: outboxQ.data.totals.pending ?? 0 }) : null,
    outboxQ.data ? t("status.bg.failedLine", { count: outboxQ.data.totals.dead ?? 0 }) : null,
  ].filter(Boolean);
  const title = (text: string) => (
    <Typography.Text type="secondary" style={{ display: "block", fontSize: fontSize.caption, marginBottom: space.xs }}>
      {text}
    </Typography.Text>
  );
  return (
    <Card
      id={BACKGROUND_ANCHOR}
      size="small"
      title={t("status.background")}
      loading={loading}
      extra={<HelpLink topic="status.workers">{t("status.bg.help")}</HelpLink>}
    >
      <Space orientation="vertical" size={space.sm} style={{ width: "100%" }}>
        <Typography.Text>{summary.join(" · ")}</Typography.Text>
        {listed.map((check) => (
          <CheckLine key={check.key} check={{ ...check, target: null }} />
        ))}
        {canReadOps && (
          <Collapse
            ghost
            size="small"
            defaultActiveKey={dead.length > 0 ? ["detail"] : []}
            items={[
              {
                key: "detail",
                label: t("common.details"),
                children: (
                  <Space orientation="vertical" size={space.lg} style={{ width: "100%" }}>
                    <div>
                      {title(t("status.bg.sectionProcesses"))}
                      <ProcessTable components={workersQ.data?.components ?? []} types={types} />
                    </div>
                    <div>
                      {title(t("status.bg.sectionQueue"))}
                      <QueueTable types={types} />
                    </div>
                    <div>
                      {title(t("status.bg.sectionFailed"))}
                      <FailedTasks tasks={dead} writable={writable} />
                    </div>
                    <Collapse
                      ghost
                      size="small"
                      items={[
                        {
                          key: "jobs",
                          label:
                            badJobs > 0
                              ? t("status.bg.jobsBad", { count: jobs.length, bad: badJobs })
                              : t("status.bg.jobsOk", { count: jobs.length }),
                          children: <JobTable jobs={jobs} />,
                        },
                      ]}
                    />
                  </Space>
                ),
              },
            ]}
          />
        )}
      </Space>
    </Card>
  );
}

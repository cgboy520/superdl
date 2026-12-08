/** Add node: pick the use, name the host, get the install command and watch that enrollment join. */

import { useQueryClient } from "@tanstack/react-query";
import { App, Button, Form, Input, Modal, Popover, Select, Space, Typography } from "antd";
import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";

import {
  formatDateTime,
  isTier,
  metaOf,
  nodeEnrollStatusMap,
  space,
  tierMap,
  TIERS,
  useApiErrorText,
  type Tier,
} from "@superdl/ui";
import { CopyField, OptionTileGroup, StatusTag } from "@superdl/ui/components";

import {
  adminKeys,
  type EnrollmentCommandOut,
  type EnrollmentRow,
  useCreateEnrollment,
  useEnrollments,
} from "../../api";
import { HelpLink } from "../../components/HelpLink";
import { useOps } from "../../lib/ops";

/** Install step the node last reported → locale key. */
export const PHASE_KEY = {
  bootstrap: "nodes.phase.bootstrap",
  precheck: "nodes.phase.precheck",
  nouveau: "nodes.phase.nouveau",
  sysctl: "nodes.phase.sysctl",
  iommu: "nodes.phase.iommu",
  driver: "nodes.phase.driver",
  nvidia_toolkit: "nodes.phase.nvidiaToolkit",
  reboot: "nodes.phase.reboot",
  registries: "nodes.phase.registries",
  agent_config: "nodes.phase.agentConfig",
  agent_install: "nodes.phase.agentInstall",
  agent_start: "nodes.phase.agentStart",
  guard: "nodes.phase.guard",
  waiting_node: "nodes.phase.waitingNode",
  joined: "nodes.phase.joined",
} as const;

/** What each use means, under the type name. */
const USE_KEY = {
  dedicated: "nodes.use.dedicated",
  shared: "nodes.use.shared",
  cpu: "nodes.use.cpu",
} as const satisfies Record<Tier, string>;

const TTL_HOURS = [24, 72, 168] as const;

export const HOSTNAME_PATTERN = /^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)*$/;

/** Where an enrollment stands: state, the step it is on, and the failure the node reported. */
/** Why an install failed, in words; the raw report of the machine stays behind "Details". */
export function EnrollStatus({ row }: { row: Pick<EnrollmentRow, "status" | "phase" | "error" | "error_code"> }) {
  const { t } = useTranslation();
  const ops = useOps();
  const phaseKey = row.phase ? metaOf(PHASE_KEY, row.phase) : undefined;
  const step = row.status === "joined" ? undefined : phaseKey ? t(phaseKey) : (row.phase ?? undefined);
  const cause = ops.label("enroll", row.error_code, "");
  return (
    <Space size={space.sm} wrap>
      <StatusTag map={nodeEnrollStatusMap} value={row.status} variant="badge" />
      {step && <Typography.Text type="secondary">{step}</Typography.Text>}
      {row.status === "failed" && cause && <Typography.Text type="danger">{cause}</Typography.Text>}
      {row.status === "failed" && row.error && (
        <Popover
          trigger="click"
          content={
            <Typography.Paragraph
              copyable
              style={{ maxWidth: 480, maxHeight: 320, overflow: "auto", whiteSpace: "pre-wrap", marginBottom: 0 }}
            >
              {row.error}
            </Typography.Paragraph>
          }
        >
          <Button type="link" size="small">
            {t("nodes.failDetail")}
          </Button>
        </Popover>
      )}
    </Space>
  );
}

/** Progress of one enrollment, polled while shown; the node list reloads once it has joined. */
function EnrollProgress({ id }: { id: number }) {
  const qc = useQueryClient();
  const { data } = useEnrollments({ refetchInterval: 5_000 });
  const row = data?.find((r) => r.id === id);
  const joined = row?.status === "joined";
  useEffect(() => {
    if (joined) void qc.invalidateQueries({ queryKey: adminKeys.nodes });
  }, [joined, qc]);
  return row ? <EnrollStatus row={row} /> : null;
}

/** The install command of an enrollment (shown once) with what it is for and how the join is going. */
export function CommandPanel({ result }: { result: EnrollmentCommandOut }) {
  const { t } = useTranslation(["admin", "shared"]);
  const { enrollment } = result;
  return (
    <Space orientation="vertical" size={space.md} style={{ width: "100%" }}>
      <Typography.Text>{t("nodes.cmdRunAsRoot")}</Typography.Text>
      <CopyField value={result.curl_command} code block label={t("nodes.copyCmd")} />
      <Typography.Text type="secondary">
        {t("nodes.cmdSummary", {
          host: enrollment.hostname ?? `#${enrollment.id}`,
          type: isTier(enrollment.tier) ? t(tierMap[enrollment.tier].labelKey) : enrollment.tier,
          time: formatDateTime(enrollment.expires_at),
        })}
      </Typography.Text>
      <EnrollProgress id={enrollment.id} />
    </Space>
  );
}

interface EnrollFormValues {
  tier: Tier;
  hostname: string;
  note?: string;
}

/** The use tiles as a form control. */
function UseField({ value, onChange }: { value?: Tier; onChange?: (v: Tier) => void }) {
  const { t } = useTranslation(["admin", "shared"]);
  return (
    <OptionTileGroup
      label={t("nodes.useLabel")}
      hideLabel
      columns={3}
      size="sm"
      value={value}
      onChange={(v) => onChange?.(v)}
      options={TIERS.map((tier) => ({
        value: tier,
        title: t(tierMap[tier].labelKey),
        description: t(USE_KEY[tier]),
      }))}
    />
  );
}

export function AddNodeModal({ open, onClose }: { open: boolean; onClose: () => void }) {
  const { t } = useTranslation();
  const errText = useApiErrorText();
  const { message } = App.useApp();
  const qc = useQueryClient();
  const [form] = Form.useForm<EnrollFormValues>();
  const [ttl, setTtl] = useState<number>(TTL_HOURS[0]);
  const [result, setResult] = useState<EnrollmentCommandOut | null>(null);
  const [idemKey, setIdemKey] = useState(() => crypto.randomUUID());
  const create = useCreateEnrollment({
    mutation: {
      onSuccess: (r) => {
        setResult(r);
        void qc.invalidateQueries({ queryKey: adminKeys.enrollments });
      },
      onError: (e) => message.error(errText(e, t("common.actionFailed", { action: t("nodes.generateCmd") }))),
    },
  });

  const close = () => {
    setResult(null);
    form.resetFields();
    setIdemKey(crypto.randomUUID());
    onClose();
  };

  const submit = async () => {
    let values: EnrollFormValues;
    try {
      values = await form.validateFields();
    } catch {
      return;
    }
    create.mutate({
      data: { tier: values.tier, hostname: values.hostname, note: values.note?.trim() || null, ttl_hours: ttl },
      idempotencyKey: idemKey,
    });
  };

  return (
    <Modal
      title={t("nodes.addNode")}
      open={open}
      onCancel={close}
      width="min(640px, 100vw)"
      destroyOnHidden
      footer={
        result ? (
          <Button type="primary" onClick={close}>
            {t("nodes.done")}
          </Button>
        ) : (
          <div
            style={{
              display: "flex",
              justifyContent: "space-between",
              alignItems: "center",
              gap: space.md,
              flexWrap: "wrap",
            }}
          >
            <HelpLink topic="nodes.add">{t("nodes.addHelp")}</HelpLink>
            <Space>
              <Select
                aria-label={t("nodes.ttlLabel")}
                value={ttl}
                onChange={setTtl}
                options={TTL_HOURS.map((hours) => ({
                  value: hours,
                  label: hours < 168 ? t("nodes.ttlHours", { hours }) : t("nodes.ttlDays", { days: hours / 24 }),
                }))}
              />
              <Button type="primary" loading={create.isPending} onClick={() => void submit()}>
                {t("nodes.generateCmd")}
              </Button>
            </Space>
          </div>
        )
      }
    >
      {result ? (
        <CommandPanel result={result} />
      ) : (
        <Form form={form} layout="vertical" requiredMark={false} initialValues={{ tier: "dedicated" }}>
          <Form.Item name="tier" label={t("nodes.useLabel")}>
            <UseField />
          </Form.Item>
          <Form.Item
            name="hostname"
            label={t("nodes.hostnameLabel")}
            rules={[{ required: true, pattern: HOSTNAME_PATTERN, message: t("nodes.hostnameRule") }]}
          >
            <Input placeholder="gpu-a3-01" maxLength={253} />
          </Form.Item>
          <Form.Item name="note" label={t("nodes.noteLabel")}>
            <Input maxLength={128} />
          </Form.Item>
        </Form>
      )}
    </Modal>
  );
}

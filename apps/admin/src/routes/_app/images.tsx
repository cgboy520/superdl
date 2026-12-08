/** Images page, two tabs: platform images (catalogue, size, how many nodes have each cached, per-node detail, edit drawer) and the images users uploaded. */

import {
  drawerWidth,
  imageCacheStatusMap,
  fontSize,
  formatBytes,
  formatDateTime,
  layout,
  POLL,
  space,
  useAutoRefresh,
} from "@superdl/ui";
import {
  CopyButton,
  EmptyState,
  GatedButton,
  Mono,
  PageContainer,
  RowActions,
  RowMoreMenu,
  TableErrorEmpty,
} from "@superdl/ui/components";
import { useQueryClient } from "@tanstack/react-query";
import { createFileRoute, useNavigate } from "@tanstack/react-router";
import {
  Alert,
  App,
  Button,
  Card,
  Drawer,
  Form,
  Input,
  InputNumber,
  Progress,
  Space,
  Switch,
  Table,
  Tabs,
  Tag,
  Tooltip,
  Typography,
} from "antd";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import {
  type ImageNodeRow,
  type ImageRow,
  isApiError,
  useAdminImages,
  useClusterStatus,
  useCreateImage,
  useDeleteImage,
  useImageNodes,
  usePrewarmImage,
  useUpdateImage,
} from "../../api";
import { useApiErrorText } from "@superdl/ui";
import { useLeaveGuard } from "../../lib/useLeaveGuard";
import { ActionButton } from "../../components/ActionButton";
import { HelpLink } from "../../components/HelpLink";
import { StatusTag } from "@superdl/ui/components";
import { canWriteOps, useAdminRole } from "../../stores/auth";
import { UserImagesTab } from "./-UserImagesTab";

type ImagesTab = "platform" | "user";

export const Route = createFileRoute("/_app/images")({
  validateSearch: (search: Record<string, unknown>): { image?: number; tab?: "user" } => ({
    image: Number.isInteger(Number(search.image)) && Number(search.image) > 0 ? Number(search.image) : undefined,
    tab: search.tab === "user" ? "user" : undefined,
  }),
  component: ImagesPage,
});

/** Largest measured download size with its per-architecture breakdown; a dash until the size has been read. */
function DownloadSize({ sizes }: { sizes: Record<string, number> }) {
  const { t } = useTranslation(["admin", "shared"]);
  const entries = Object.entries(sizes).sort(([a], [b]) => a.localeCompare(b));
  if (entries.length === 0) {
    return (
      <Tooltip title={t("images.sizePending")}>
        <Typography.Text type="secondary">—</Typography.Text>
      </Tooltip>
    );
  }
  return (
    <Tooltip title={entries.map(([arch, bytes]) => `${arch}: ${formatBytes(bytes)}`).join(" · ")}>
      <span>{formatBytes(Math.max(...entries.map(([, bytes]) => bytes)))}</span>
    </Tooltip>
  );
}

interface ImageFormValues {
  framework: string;
  framework_version: string;
  python_version: string;
  cuda_version: string;
  image_ref: string;
  sort: number;
  prewarm_enabled: boolean;
}

/** Row expansion: which nodes have the image cached, polled while expanded. */
function ImageNodesPanel({ imageId }: { imageId: number }) {
  const { t } = useTranslation(["admin", "shared"]);
  const { data, isError, error, refetch } = useImageNodes(imageId, { refetchInterval: POLL.steady });
  return (
    <Table<ImageNodeRow>
      size="small"
      rowKey="node_name"
      dataSource={data ?? []}
      pagination={false}
      locale={{
        emptyText: (
          <TableErrorEmpty
            isError={isError}
            isForbidden={isApiError(error) && error.status === 403}
            onRetry={() => void refetch()}
            compact
          >
            {t("images.nodesEmpty")}
          </TableErrorEmpty>
        ),
      }}
      columns={[
        { title: t("images.colNode"), dataIndex: "node_name", render: (v: string) => <Mono>{v}</Mono> },
        {
          title: t("images.colCacheStatus"),
          dataIndex: "status",
          width: 120,
          render: (v: string) => <StatusTag map={imageCacheStatusMap} value={v} variant="badge" />,
        },
        {
          title: t("images.colError"),
          dataIndex: "last_error",
          width: 320,
          render: (v: string | null) =>
            v ? (
              <Tooltip title={v}>
                <Typography.Text type="danger" ellipsis style={{ maxWidth: 300 }}>
                  {v}
                </Typography.Text>
              </Tooltip>
            ) : (
              "-"
            ),
        },
        {
          title: t("images.colCheckedAt"),
          dataIndex: "checked_at",
          width: 170,
          render: (v: string | null) => (v ? formatDateTime(v) : "-"),
        },
      ]}
    />
  );
}

function ImagesPage() {
  const { t } = useTranslation(["admin", "shared"]);
  const errText = useApiErrorText();
  const { message } = App.useApp();
  const writable = canWriteOps(useAdminRole());
  const gate = writable ? undefined : t("common.opsOnly");
  const qc = useQueryClient();
  const autoRefresh = useAutoRefresh(POLL.ticket);
  const {
    data: images,
    queryKey,
    dataUpdatedAt,
    isLoading,
    isError,
    isRefetching,
    error,
    refetch,
  } = useAdminImages({ refetchInterval: autoRefresh.refetchInterval });
  const [editing, setEditing] = useState<ImageRow | "new" | null>(null);
  const [dirty, setDirty] = useState(false);
  const leave = useLeaveGuard(dirty);
  const closeEdit = () => {
    setDirty(false);
    setEditing(null);
  };
  const { data: cluster } = useClusterStatus();
  const registryPrefix = cluster?.config.registry_host
    ? `${cluster.config.registry_host}/${cluster.config.registry_project ?? "superdl"}/`
    : "harbor.example.com/superdl/";
  const [form] = Form.useForm<ImageFormValues>();
  const navigate = useNavigate({ from: "/images" });
  const expandedImage = Route.useSearch({ select: (s) => s.image });
  const tab: ImagesTab = Route.useSearch({ select: (s) => s.tab }) ?? "platform";
  const setExpandedImage = (id: number | undefined) =>
    void navigate({ to: "/images", replace: true, search: (prev) => ({ ...prev, image: id }) });
  const setTab = (key: string) =>
    void navigate({ to: "/images", replace: true, search: key === "user" ? { tab: "user" } : {} });

  const refresh = () => void qc.invalidateQueries({ queryKey });
  const create = useCreateImage({
    mutation: {
      onSuccess: () => {
        message.success(t("common.actionDone", { action: t("images.newImage") }));
        closeEdit();
        refresh();
      },
      onError: (e) => message.error(errText(e, t("common.actionFailed", { action: t("images.newImage") }))),
    },
  });
  const update = useUpdateImage({
    mutation: {
      onSuccess: () => {
        message.success(t("common.actionDone", { action: t("images.save") }));
        closeEdit();
        refresh();
      },
      onError: (e) => message.error(errText(e, t("common.actionFailed", { action: t("images.save") }))),
    },
  });
  const del = useDeleteImage();
  const prewarm = usePrewarmImage({
    mutation: {
      onSuccess: (r) => {
        if (r.enqueued > 0) message.success(t("images.prewarmStarted", { count: r.enqueued }));
        else message.info(t("images.prewarmNone"));
        refresh();
      },
      onError: (e) => message.error(errText(e, t("common.actionFailed", { action: t("images.prewarmNow") }))),
    },
  });

  const openEdit = (img: ImageRow | "new") => {
    setDirty(false);
    setEditing(img);
    if (img === "new") {
      form.resetFields();
      form.setFieldsValue({
        sort: 0,
        prewarm_enabled: true,
        image_ref: registryPrefix,
      });
    } else {
      form.setFieldsValue(img);
    }
  };

  const submit = async () => {
    let values: ImageFormValues;
    try {
      values = await form.validateFields();
    } catch {
      return;
    }
    if (editing === "new") {
      create.mutate({ data: values });
    } else if (editing) {
      update.mutate({ imageId: editing.id, data: values });
    }
  };

  return (
    <PageContainer
      width="full"
      title={t("menu.images")}
      freshness={
        tab === "platform"
          ? {
              updatedAt: dataUpdatedAt,
              intervalMs: autoRefresh.intervalMs,
              paused: autoRefresh.paused,
              onTogglePause: autoRefresh.toggle,
              onRefresh: () => void refetch(),
              refreshing: isRefetching,
            }
          : undefined
      }
      extra={
        tab === "platform" ? (
          <Space size={space.md}>
            <HelpLink topic="images.prewarm">{t("images.prewarmHelp")}</HelpLink>
            <GatedButton type="primary" reason={gate} onClick={() => openEdit("new")}>
              {t("images.newImage")}
            </GatedButton>
          </Space>
        ) : undefined
      }
    >
      <Tabs
        activeKey={tab}
        onChange={setTab}
        items={[
          { key: "platform", label: t("images.tabPlatform"), children: platformTab() },
          { key: "user", label: t("images.tabUser"), children: <UserImagesTab writable={writable} /> },
        ]}
      />
      {leave.modal}
    </PageContainer>
  );

  function platformTab() {
    return (
      <Card>
        <Table<ImageRow>
          sticky={{ offsetHeader: layout.topBarHeight }}
          rowKey="id"
          loading={isLoading}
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
          dataSource={images ?? []}
          pagination={false}
          expandable={{
            expandedRowRender: (r) => <ImageNodesPanel imageId={r.id} />,
            expandedRowKeys: expandedImage != null ? [expandedImage] : [],
            onExpand: (open, r) => setExpandedImage(open ? r.id : undefined),
          }}
          columns={[
            {
              title: t("images.colImage"),
              width: 210,
              render: (_, r) => (
                <Space orientation="vertical" size={0}>
                  <span>{`${r.framework} ${r.framework_version}`}</span>
                  <Typography.Text type="secondary" style={{ fontSize: fontSize.caption }}>
                    {`Python ${r.python_version} · CUDA ${r.cuda_version}`}
                  </Typography.Text>
                </Space>
              ),
            },
            {
              title: t("images.colImageRef"),
              dataIndex: "image_ref",
              render: (v: string) => (
                <span style={{ display: "flex", alignItems: "center", gap: space.xs, minWidth: 0 }}>
                  <Typography.Text ellipsis={{ tooltip: true }} style={{ maxWidth: 250 }}>
                    {v}
                  </Typography.Text>
                  <span style={{ flexShrink: 0 }}>
                    <CopyButton text={v} />
                  </span>
                </span>
              ),
            },
            {
              title: t("images.colSize"),
              width: 110,
              align: "right",
              render: (_, r) => <DownloadSize sizes={r.download_bytes_by_arch ?? {}} />,
            },
            {
              title: t("images.colPrewarm"),
              dataIndex: "prewarm_enabled",
              width: 80,
              render: (v: boolean, r) => (
                <Tooltip title={gate}>
                  <Switch
                    checked={v}
                    disabled={!writable}
                    aria-label={t("images.colPrewarm")}
                    loading={update.isPending && update.variables.imageId === r.id}
                    onChange={(on) => update.mutate({ imageId: r.id, data: { prewarm_enabled: on } })}
                  />
                </Tooltip>
              ),
            },
            {
              title: t("images.colCoverage"),
              width: 180,
              render: (_, r) => {
                if (!r.prewarm_enabled) return "—";
                if (r.coverage.total === 0)
                  return <Typography.Text type="secondary">{t("images.waiting")}</Typography.Text>;
                return (
                  <Space>
                    <Progress
                      percent={r.coverage.pct}
                      size="small"
                      showInfo={false}
                      style={{ width: 100 }}
                      status={r.failed_nodes > 0 ? "exception" : undefined}
                    />
                    <Typography.Text type="secondary" style={{ fontSize: fontSize.caption }}>
                      {r.coverage.cached}/{r.coverage.total}
                    </Typography.Text>
                    {r.failed_nodes > 0 && (
                      <Tag
                        color="red"
                        style={{ cursor: "pointer" }}
                        role="button"
                        tabIndex={0}
                        onClick={() => setExpandedImage(r.id)}
                        onKeyDown={(e) => {
                          if (e.key === "Enter" || e.key === " ") setExpandedImage(r.id);
                        }}
                      >
                        {t("images.failedCount", { count: r.failed_nodes })}
                      </Tag>
                    )}
                  </Space>
                );
              },
            },
            {
              title: t("images.colActions"),
              width: 230,
              render: (_, r) => (
                <RowActions
                  primary={
                    <GatedButton
                      size="small"
                      reason={gate ?? (r.prewarm_enabled ? undefined : t("images.prewarmOff"))}
                      loading={prewarm.isPending && prewarm.variables.imageId === r.id}
                      onClick={() => prewarm.mutate({ imageId: r.id })}
                    >
                      {t("images.prewarmNow")}
                    </GatedButton>
                  }
                  secondary={
                    <GatedButton size="small" reason={gate} onClick={() => openEdit(r)}>
                      {t("images.edit")}
                    </GatedButton>
                  }
                  more={
                    <RowMoreMenu>
                      <ActionButton
                        label={t("images.delete")}
                        type="text"
                        target={`${r.framework} ${r.framework_version}`}
                        title={t("images.deleteTitle")}
                        mode="confirm"
                        consequence={t("images.deleteConsequence")}
                        danger
                        disabledReason={gate}
                        onSubmit={async () => {
                          await del.mutateAsync({ imageId: r.id });
                          refresh();
                        }}
                      />
                    </RowMoreMenu>
                  }
                />
              ),
            },
          ]}
        />
        <Drawer
          title={
            editing === "new"
              ? t("images.newImage")
              : t("images.editTitle", { name: typeof editing === "object" && editing ? editing.framework : "" })
          }
          open={editing !== null}
          onClose={() => {
            leave.confirmLeave(closeEdit);
          }}
          size={drawerWidth.md}
          footer={
            <Space style={{ display: "flex", justifyContent: "flex-end" }}>
              <Button
                onClick={() => {
                  leave.confirmLeave(closeEdit);
                }}
              >
                {t("common.cancel", { ns: "shared" })}
              </Button>
              <Button type="primary" loading={create.isPending || update.isPending} onClick={() => void submit()}>
                {t("images.save")}
              </Button>
            </Space>
          }
        >
          <Form form={form} layout="vertical" onValuesChange={() => setDirty(true)}>
            <Form.Item name="framework" label={t("images.frameworkLabel")} rules={[{ required: true }]}>
              <Input placeholder="PyTorch" />
            </Form.Item>
            <Form.Item name="framework_version" label={t("images.frameworkVersionLabel")} rules={[{ required: true }]}>
              <Input placeholder="2.9.0" />
            </Form.Item>
            <Form.Item name="python_version" label={t("images.pythonVersionLabel")} rules={[{ required: true }]}>
              <Input placeholder="3.12" />
            </Form.Item>
            <Form.Item name="cuda_version" label={t("images.cudaVersionLabel")} rules={[{ required: true }]}>
              <Input placeholder="12.8" />
            </Form.Item>
            {editing !== "new" && (
              <Alert type="warning" showIcon style={{ marginBottom: 16 }} title={t("images.refChangeWarn")} />
            )}
            <Form.Item
              name="image_ref"
              label={t("images.imageRefLabel")}
              rules={[
                { required: true, min: 3 },
                {
                  validator: (_, v: string) =>
                    v && !/@sha256:[0-9a-f]{64}$/.test(v)
                      ? Promise.reject(new Error(t("images.tagRule")))
                      : Promise.resolve(),
                },
              ]}
            >
              <Input placeholder={`${registryPrefix}pytorch:2.13.0-cu132-py313@sha256:…`} />
            </Form.Item>
            <Form.Item name="sort" label={t("images.sortLabel")}>
              <InputNumber min={0} max={9999} style={{ width: "100%" }} />
            </Form.Item>
            <Form.Item name="prewarm_enabled" label={t("images.prewarmEnabledLabel")} valuePropName="checked">
              <Switch />
            </Form.Item>
          </Form>
        </Drawer>
      </Card>
    );
  }
}

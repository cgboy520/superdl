/** Announcements: publish to every active user, list what was published, revoke at once. */

import { useQueryClient } from "@tanstack/react-query";
import { App, Card, Form, Input, Table, Tooltip } from "antd";
import type { TableColumnsType } from "antd";
import { useTranslation } from "react-i18next";

import { announcementStatusMap, formatDateTime, idemKeyOf, space, useApiErrorText, useFormDraft } from "@superdl/ui";
import { GatedButton, StatusTag, TableErrorEmpty } from "@superdl/ui/components";

import {
  type AnnouncementRow,
  isApiError,
  useAnnouncements,
  usePublishAnnouncement,
  useRevokeAnnouncement,
} from "../../api";
import { ActionButton } from "../../components/ActionButton";
import { LIST_CAPS, ListCapNote } from "../../components/ListCapNote";
import { canWriteOps, useAdminRole } from "../../stores/auth";

interface Draft {
  title: string;
  content: string;
}

export function AnnouncementsSection() {
  const { t } = useTranslation();
  const errText = useApiErrorText();
  const { message } = App.useApp();
  const writable = canWriteOps(useAdminRole());
  const qc = useQueryClient();
  const [form] = Form.useForm<Draft>();
  const draft = useFormDraft<Draft>("announcement-new");
  const { data, queryKey, isLoading, isError, error, refetch } = useAnnouncements();
  const revoke = useRevokeAnnouncement();
  const rows: AnnouncementRow[] = data ?? [];
  const refresh = () => void qc.invalidateQueries({ queryKey });

  const publish = usePublishAnnouncement({
    mutation: {
      onSuccess: (d) => {
        message.success(t("settings.announce.published", { n: d.reached }));
        form.resetFields();
        draft.clear();
        refresh();
      },
      onError: (e) => message.error(errText(e, t("common.actionFailed", { action: t("settings.announce.publish") }))),
    },
  });
  const submit = async () => {
    let values: Draft;
    try {
      values = await form.validateFields();
    } catch {
      return;
    }
    publish.mutate({ data: values, idempotencyKey: idemKeyOf("ann", [values.title, values.content]) });
  };

  const columns: TableColumnsType<AnnouncementRow> = [
    {
      title: t("settings.announce.title"),
      dataIndex: "title",
      ellipsis: true,
      render: (v: string, r) => (
        <Tooltip title={r.content}>
          <span>{v}</span>
        </Tooltip>
      ),
    },
    { title: t("settings.announce.colPublishedAt"), dataIndex: "created_at", width: 170, render: formatDateTime },
    { title: t("settings.announce.colReached"), dataIndex: "reached", width: 90, align: "right" },
    {
      title: t("settings.announce.colStatus"),
      dataIndex: "status",
      width: 110,
      render: (v: string, r) => (
        <Tooltip
          title={r.revoked_at ? t("settings.announce.revokedAt", { time: formatDateTime(r.revoked_at) }) : undefined}
        >
          <span>
            <StatusTag map={announcementStatusMap} value={v} />
          </span>
        </Tooltip>
      ),
    },
  ];
  if (writable) {
    columns.push({
      title: t("settings.colActions"),
      key: "actions",
      width: 90,
      render: (_, r) =>
        r.status === "published" ? (
          <ActionButton
            label={t("settings.announce.revoke")}
            title={t("settings.announce.revokeTitle")}
            danger
            onSubmit={async () => {
              await revoke.mutateAsync({ announcementId: r.id });
              refresh();
            }}
          />
        ) : null,
    });
  }

  return (
    <Card title={t("settings.section.announcements")}>
      {writable && (
        <Form
          form={form}
          layout="vertical"
          style={{ maxWidth: 640, marginBottom: space.lg }}
          initialValues={draft.load()}
          onValuesChange={() => draft.save(form.getFieldsValue(true) as Partial<Draft>)}
        >
          <Form.Item
            name="title"
            label={t("settings.announce.title")}
            rules={[{ required: true, min: 2, max: 128, message: t("settings.announce.titleRule") }]}
          >
            <Input placeholder={t("settings.announce.titlePlaceholder")} />
          </Form.Item>
          <Form.Item
            name="content"
            label={t("settings.announce.content")}
            rules={[{ required: true, min: 2, max: 2000, message: t("settings.announce.contentRule") }]}
          >
            <Input.TextArea rows={4} placeholder={t("settings.announce.contentPlaceholder")} />
          </Form.Item>
          <GatedButton type="primary" loading={publish.isPending} onClick={() => void submit()}>
            {t("settings.announce.publish")}
          </GatedButton>
        </Form>
      )}
      <Table<AnnouncementRow>
        rowKey="id"
        size="small"
        loading={isLoading}
        locale={{
          emptyText: (
            <TableErrorEmpty
              isError={isError}
              isForbidden={isApiError(error) && error.status === 403}
              onRetry={() => void refetch()}
            />
          ),
        }}
        pagination={false}
        scroll={{ x: 640 }}
        dataSource={rows}
        columns={columns}
      />
      <ListCapNote rows={rows.length} cap={LIST_CAPS.announcements} />
    </Card>
  );
}

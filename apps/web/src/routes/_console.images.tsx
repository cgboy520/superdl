/** My images: upload image archives (.tar / .tar.gz / .tgz / .zip) in resumable 8 MiB chunks, follow the import, share a ready image with the tenant, delete. Quotas come from /policies; what an image can run as and its architecture are read from the image config. */

import type { CustomImageOut } from "@superdl/api-client";
import {
  customImageStatusMap,
  fontSize,
  formatBytes,
  formatDate,
  formatDateTime,
  idemKeyOf,
  space,
  useApiErrorText,
} from "@superdl/ui";
import {
  CopyButton,
  EmptyState,
  GatedButton,
  PageContainer,
  StatusTag,
  TableErrorEmpty,
  useConfirm,
} from "@superdl/ui/components";
import { InboxOutlined } from "@ant-design/icons";
import { createFileRoute } from "@tanstack/react-router";
import {
  App,
  Button,
  Card,
  Checkbox,
  Grid,
  Input,
  Modal,
  Progress,
  Skeleton,
  Space,
  Switch,
  Table,
  Tag,
  Typography,
  Upload,
} from "antd";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import {
  ARCHIVE_ACCEPT,
  ChunkSizeMismatch,
  firstChunk,
  isArchiveName,
  repoNameOf,
  sha256Hex,
} from "../api/imageUpload";
import { useDeleteCustomImage, useStartImageUpload, useUpdateCustomImage } from "../api/mutations";
import { useCustomImages, useMyOrg, usePolicies } from "../api/queries";
import { keys } from "../api/keys";
import { RealNameNotice } from "../components/Detour";
import { Field } from "../components/Field";
import { imageLabel } from "../components/create/MyImagePicker";
import { HelpLink } from "../features/help/HelpLink";
import { requireAuth } from "../lib/guard";
import { useRealName } from "../lib/useRealName";
import {
  cancelImageUpload,
  imageUploadStore,
  isUploadActive,
  startImageUpload,
  useImageUploads,
  type UploadState,
} from "../stores/imageUploads";
import { useQueryClient } from "@tanstack/react-query";

export const Route = createFileRoute("/_console/images")({
  beforeLoad: requireAuth,
  component: ImagesPage,
});

const QUOTA_STATUSES = new Set(["uploading", "importing", "ready", "failed"]);
const TAG_RE = /^[A-Za-z0-9_][A-Za-z0-9._-]{0,127}$/;
const REPO_RE = /^[a-z0-9]+(?:[._-][a-z0-9]+)*$/;

const imageBytes = (img: CustomImageOut) => img.size_bytes ?? img.upload_bytes;

function useRefreshImages() {
  const queryClient = useQueryClient();
  return () => void queryClient.invalidateQueries({ queryKey: keys.customImages.all });
}

/** Upload failures from the chunk loop: API refusals by catalog key, a stale page asks for a reload. */
function useUploadErrorText() {
  const { t } = useTranslation();
  const errText = useApiErrorText();
  return (err: unknown) => (err instanceof ChunkSizeMismatch ? t("images.reloadPage") : errText(err));
}

/** Image count and space used against the /policies quotas, one line beside the page title. */
function QuotaLine({ images }: { images: CustomImageOut[] }) {
  const { t } = useTranslation();
  const { data: policies } = usePolicies();
  if (!policies) return null;
  const mine = images.filter((i) => i.owned && QUOTA_STATUSES.has(i.status));
  const usedBytes = mine.reduce((acc, i) => acc + imageBytes(i), 0);
  return (
    <Typography.Text type="secondary" style={{ fontSize: fontSize.caption }}>
      {t("images.quotaLine", {
        n: mine.length,
        max: policies.custom_image_max_count,
        used: formatBytes(usedBytes),
        total: policies.custom_image_max_total_gb,
      })}
    </Typography.Text>
  );
}

/** Pick a file, name the image, open the upload session and hand the chunks to the upload store. */
function UploadModal({ open, onClose, inTenant }: { open: boolean; onClose: () => void; inTenant: boolean }) {
  const { t } = useTranslation();
  const { message } = App.useApp();
  const refresh = useRefreshImages();
  const uploadError = useUploadErrorText();
  const { data: policies } = usePolicies();
  const [file, setFile] = useState<File | null>(null);
  const [name, setName] = useState("");
  const [tag, setTag] = useState("latest");
  const [description, setDescription] = useState("");
  const [shared, setShared] = useState(false);
  const [hashing, setHashing] = useState(false);
  const [seq] = useState(() => crypto.randomUUID());
  const start = useStartImageUpload({ silentError: true });
  const nameError = name && !REPO_RE.test(name) ? t("images.nameInvalid") : null;
  const tagError = tag && !TAG_RE.test(tag) ? t("images.tagInvalid") : null;
  const ready = file != null && name !== "" && tag !== "" && !nameError && !tagError;

  const pick = (f: File) => {
    if (!isArchiveName(f.name)) {
      message.error(t("images.formatHint"));
      return;
    }
    setFile(f);
    if (!name) setName(repoNameOf(f.name));
  };
  const submit = async () => {
    if (!file || !ready) return;
    setHashing(true);
    try {
      const firstSha = await sha256Hex(firstChunk(file));
      const image = await start.mutateAsync({
        body: {
          name,
          tag,
          filename: file.name,
          size_bytes: file.size,
          first_chunk_sha256: firstSha,
          description: description.trim() || null,
          shared_with_org: inTenant && shared,
        },
        idempotencyKey: idemKeyOf("image", [seq, name, tag, file.name, file.size, firstSha]),
      });
      startImageUpload(file, image, refresh);
      message.success(t("images.uploadStarted", { name: imageLabel(image) }));
      onClose();
    } catch (err) {
      message.error(uploadError(err));
    } finally {
      setHashing(false);
    }
  };
  return (
    <Modal
      title={t("images.uploadTitle")}
      open={open}
      onCancel={onClose}
      onOk={() => void submit()}
      okText={t("images.uploadSubmit")}
      okButtonProps={{ disabled: !ready }}
      confirmLoading={hashing || start.isPending}
      width={640}
      destroyOnHidden
    >
      <Space orientation="vertical" size={space.md} style={{ width: "100%" }}>
        <Upload.Dragger
          accept={ARCHIVE_ACCEPT}
          multiple={false}
          showUploadList={false}
          beforeUpload={(f) => {
            pick(f);
            return false;
          }}
        >
          <p className="ant-upload-drag-icon">
            <InboxOutlined />
          </p>
          <p className="ant-upload-text">{file ? `${file.name} · ${formatBytes(file.size)}` : t("images.dropHint")}</p>
          <p className="ant-upload-hint">
            {policies ? t("images.dropLimit", { max: policies.custom_image_max_upload_gb }) : t("images.formatHint")}
          </p>
        </Upload.Dragger>
        <Space size={space.md} style={{ width: "100%" }} wrap>
          <Field label={t("images.nameLabel")} required error={nameError}>
            <Input
              maxLength={64}
              aria-label={t("images.nameLabel")}
              value={name}
              onChange={(e) => setName(e.target.value.toLowerCase())}
              style={{ width: 280 }}
              className="mono"
            />
          </Field>
          <Field label={t("images.tagLabel")} required error={tagError}>
            <Input
              maxLength={128}
              aria-label={t("images.tagLabel")}
              value={tag}
              onChange={(e) => setTag(e.target.value)}
              style={{ width: 200 }}
              className="mono"
            />
          </Field>
        </Space>
        <Field label={t("images.descriptionLabel")}>
          <Input
            maxLength={200}
            aria-label={t("images.descriptionLabel")}
            value={description}
            onChange={(e) => setDescription(e.target.value)}
          />
        </Field>
        {inTenant && (
          <Checkbox checked={shared} onChange={(e) => setShared(e.target.checked)}>
            {t("images.shareWithTenant")}
          </Checkbox>
        )}
        <Typography.Text type="secondary" style={{ fontSize: fontSize.caption }}>
          {t("images.uploadNote")}
        </Typography.Text>
      </Space>
    </Modal>
  );
}

/** A reload lost the File: pick the same archive again to continue where the server's bitmap left off. */
function ResumeModal({ image, onClose }: { image: CustomImageOut | null; onClose: () => void }) {
  const { t } = useTranslation();
  const { message } = App.useApp();
  const refresh = useRefreshImages();
  return (
    <Modal
      title={t("images.resumeTitle", { name: image ? imageLabel(image) : "" })}
      open={Boolean(image)}
      onCancel={onClose}
      footer={null}
      destroyOnHidden
    >
      {image && (
        <Space orientation="vertical" size={space.md} style={{ width: "100%" }}>
          <Typography.Text>
            {t("images.resumeBody", { file: image.filename, size: formatBytes(image.upload_bytes) })}
          </Typography.Text>
          <Upload.Dragger
            accept={ARCHIVE_ACCEPT}
            multiple={false}
            showUploadList={false}
            beforeUpload={(f) => {
              if (f.size !== image.upload_bytes) {
                message.error(t("images.resumeWrongFile"));
                return false;
              }
              startImageUpload(f, image, refresh);
              onClose();
              return false;
            }}
          >
            <p className="ant-upload-drag-icon">
              <InboxOutlined />
            </p>
            <p className="ant-upload-text">{t("images.resumePick")}</p>
          </Upload.Dragger>
        </Space>
      )}
    </Modal>
  );
}

function StatusCell({ image, upload }: { image: CustomImageOut; upload: UploadState | undefined }) {
  const { t } = useTranslation();
  const errText = useApiErrorText();
  const uploadError = useUploadErrorText();
  if (image.status === "uploading" && upload && upload.phase !== "done") {
    const pct = Math.floor((upload.sentBytes / Math.max(1, upload.totalBytes)) * 100);
    return (
      <Space orientation="vertical" size={0} style={{ minWidth: 180 }}>
        <StatusTag map={customImageStatusMap} value="uploading" variant="badge" />
        {upload.phase === "failed" ? (
          <Typography.Text type="danger" style={{ fontSize: fontSize.caption }}>
            {uploadError(upload.error)}
          </Typography.Text>
        ) : upload.phase === "cancelled" ? (
          <Typography.Text type="secondary" style={{ fontSize: fontSize.caption }}>
            {t("images.uploadPaused")}
          </Typography.Text>
        ) : (
          <Progress percent={pct} size="small" aria-label={t("images.uploadProgress")} />
        )}
      </Space>
    );
  }
  if (image.status === "uploading") {
    return (
      <Space orientation="vertical" size={0} style={{ maxWidth: 240 }}>
        <StatusTag map={customImageStatusMap} value="uploading" variant="badge" />
        <Typography.Text type="secondary" style={{ fontSize: fontSize.caption }}>
          {t("images.uploadInterrupted", { time: formatDateTime(image.upload_expires_at) })}
        </Typography.Text>
      </Space>
    );
  }
  if (image.status === "importing") {
    const pct = Math.floor((image.progress_bytes / Math.max(1, image.upload_bytes)) * 100);
    return (
      <Space orientation="vertical" size={0} style={{ minWidth: 180 }}>
        <StatusTag map={customImageStatusMap} value="importing" variant="badge" />
        <Progress percent={pct} size="small" status="active" aria-label={t("images.importProgress")} />
      </Space>
    );
  }
  if (image.status === "failed") {
    return (
      <Space orientation="vertical" size={0} style={{ maxWidth: 320 }}>
        <StatusTag map={customImageStatusMap} value="failed" variant="badge" />
        <Typography.Text type="danger" style={{ fontSize: fontSize.caption }}>
          {errText(
            { message_key: image.error_key, message: image.error_detail ?? undefined },
            t("images.failedUnknown"),
          )}
        </Typography.Text>
      </Space>
    );
  }
  return <StatusTag map={customImageStatusMap} value={image.status} variant="badge" />;
}

function UsableFor({ image }: { image: CustomImageOut }) {
  const { t } = useTranslation();
  if (image.status !== "ready") return <>—</>;
  return <>{image.dev_ready ? t("images.devReady") : t("images.serviceOnly")}</>;
}

function ImagesPage() {
  const { t } = useTranslation();
  const { message } = App.useApp();
  const confirm = useConfirm();
  const screens = Grid.useBreakpoint();
  const q = useCustomImages();
  const { data: org } = useMyOrg();
  const inTenant = Boolean(org?.org);
  const uploads = useImageUploads();
  const { missing: unverified } = useRealName();
  const [uploadOpen, setUploadOpen] = useState(false);
  const [resumeTarget, setResumeTarget] = useState<CustomImageOut | null>(null);
  const update = useUpdateCustomImage();
  const del = useDeleteCustomImage({ onSuccess: () => message.success(t("images.deleted")) });
  const images = (q.data ?? []).filter((i) => i.status !== "deleting" || i.owned);
  const showShared = inTenant || images.some((i) => i.shared_with_org);

  const askDelete = (img: CustomImageOut) => {
    const upload = uploads[img.uuid];
    confirm({
      title: t("images.deleteTitle", { name: imageLabel(img) }),
      consequences: [
        img.status === "ready" ? t("images.deleteReady") : t("images.deleteUpload"),
        ...(img.shared_with_org ? [t("images.deleteShared")] : []),
      ],
      danger: true,
      okText: t("images.delete"),
      onOk: async () => {
        if (isUploadActive(upload)) cancelImageUpload(img.uuid);
        await del.mutateAsync(img.uuid);
        imageUploadStore.getState().clear(img.uuid);
      },
    });
  };
  const nameOf = (r: CustomImageOut) => (
    <Space orientation="vertical" size={0} style={{ minWidth: 0 }}>
      <Space size={space.xs}>
        <Typography.Text strong className="mono" style={{ overflowWrap: "anywhere" }}>
          {imageLabel(r)}
        </Typography.Text>
        {r.status === "ready" && r.image_ref && <CopyButton text={r.image_ref} ariaLabel={t("images.copyRef")} />}
      </Space>
      {r.description && (
        <Typography.Text type="secondary" style={{ fontSize: fontSize.caption }}>
          {r.description}
        </Typography.Text>
      )}
      {!r.owned && (
        <Typography.Text type="secondary" style={{ fontSize: fontSize.caption }}>
          {t("images.sharedBy", { owner: r.owner_label ?? "" })}
        </Typography.Text>
      )}
    </Space>
  );
  const sharedOf = (r: CustomImageOut) =>
    r.owned && inTenant ? (
      <Switch
        size="small"
        checked={r.shared_with_org}
        aria-label={t("images.shareWithTenant")}
        disabled={r.status === "deleting"}
        loading={update.isPending && update.variables.uuid === r.uuid}
        onChange={(v) => update.mutate({ uuid: r.uuid, body: { shared_with_org: v } })}
      />
    ) : r.shared_with_org ? (
      <Tag variant="filled">{t("images.shared")}</Tag>
    ) : (
      "—"
    );
  const actionsOf = (r: CustomImageOut) => {
    const upload = uploads[r.uuid];
    if (!r.owned || r.status === "deleting") return null;
    return (
      <Space size={space.xs} wrap>
        {r.status === "uploading" && isUploadActive(upload) && (
          <Button size="small" onClick={() => cancelImageUpload(r.uuid)}>
            {t("images.pause")}
          </Button>
        )}
        {r.status === "uploading" && !isUploadActive(upload) && (
          <Button size="small" onClick={() => setResumeTarget(r)}>
            {t("images.resume")}
          </Button>
        )}
        <Button size="small" danger disabled={r.status === "importing"} onClick={() => askDelete(r)}>
          {t("images.delete")}
        </Button>
      </Space>
    );
  };

  const uploadButton = (
    <GatedButton
      type="primary"
      reason={unverified ? t("detour.realNameNeeded") : undefined}
      onClick={() => setUploadOpen(true)}
    >
      {t("images.upload")}
    </GatedButton>
  );

  return (
    <PageContainer
      title={t("images.title")}
      tags={<QuotaLine images={q.data ?? []} />}
      extra={
        <>
          <HelpLink topic="images" anchor="upload">
            {t("images.recipeTitle")}
          </HelpLink>
          {uploadButton}
        </>
      }
    >
      <Space orientation="vertical" size={space.lg} style={{ width: "100%" }}>
        <RealNameNotice />
        {q.isError ? (
          <Card>
            <TableErrorEmpty isError onRetry={() => void q.refetch()} />
          </Card>
        ) : images.length === 0 && !q.isLoading ? (
          <Card>
            <EmptyState description={t("images.empty")} action={uploadButton} />
          </Card>
        ) : screens.md ? (
          <Card>
            <Table<CustomImageOut>
              rowKey="uuid"
              loading={q.isLoading}
              locale={{ emptyText: <Skeleton active title={false} paragraph={{ rows: 3 }} /> }}
              pagination={false}
              scroll={{ x: "max-content" }}
              dataSource={images}
              columns={[
                { title: t("images.colImage"), render: (_, r) => nameOf(r) },
                { title: t("images.colStatus"), render: (_, r) => <StatusCell image={r} upload={uploads[r.uuid]} /> },
                {
                  title: t("images.colArch"),
                  render: (_, r) => (r.architecture ? <Tag variant="filled">{r.architecture}</Tag> : "—"),
                },
                { title: t("images.colSize"), render: (_, r) => formatBytes(imageBytes(r)) },
                { title: t("images.colDev"), render: (_, r) => <UsableFor image={r} /> },
                ...(showShared
                  ? [{ title: t("images.colShared"), render: (_: unknown, r: CustomImageOut) => sharedOf(r) }]
                  : []),
                { title: t("images.colCreated"), render: (_, r) => formatDate(r.created_at) },
                { title: t("images.colActions"), fixed: "right", render: (_, r) => actionsOf(r) },
              ]}
            />
          </Card>
        ) : q.isLoading ? (
          <Card>
            <Skeleton active title={false} paragraph={{ rows: 3 }} />
          </Card>
        ) : (
          <Space orientation="vertical" size={space.md} style={{ width: "100%" }}>
            {images.map((r) => (
              <Card key={r.uuid} size="small" data-row-key={r.uuid}>
                <Space orientation="vertical" size={space.sm} style={{ width: "100%" }}>
                  {nameOf(r)}
                  <StatusCell image={r} upload={uploads[r.uuid]} />
                  <Typography.Text type="secondary" style={{ fontSize: fontSize.caption }}>
                    {[r.architecture, formatBytes(imageBytes(r)), formatDate(r.created_at)].filter(Boolean).join(" · ")}
                  </Typography.Text>
                  {r.status === "ready" && (
                    <Typography.Text type="secondary" style={{ fontSize: fontSize.caption }}>
                      {t("images.colDev")}: <UsableFor image={r} />
                    </Typography.Text>
                  )}
                  {showShared &&
                    (r.owned && inTenant ? (
                      <Space size={space.sm}>
                        {sharedOf(r)}
                        <Typography.Text>{t("images.shareWithTenant")}</Typography.Text>
                      </Space>
                    ) : (
                      r.shared_with_org && sharedOf(r)
                    ))}
                  {actionsOf(r)}
                </Space>
              </Card>
            ))}
          </Space>
        )}
      </Space>
      <UploadModal open={uploadOpen} onClose={() => setUploadOpen(false)} inTenant={inTenant} />
      <ResumeModal image={resumeTarget} onClose={() => setResumeTarget(null)} />
    </PageContainer>
  );
}

/** Spec create / edit drawer: the operator picks the card and the type, the placement query says what the card can do, the side panel estimates stock. */

import {
  App,
  Button,
  Card,
  Checkbox,
  Collapse,
  Drawer,
  Form,
  Input,
  InputNumber,
  Radio,
  Select,
  Space,
  Spin,
  Typography,
} from "antd";
import { useEffect, useMemo, useState, type CSSProperties, type ReactNode } from "react";
import { useTranslation } from "react-i18next";

import {
  drawerWidth,
  fontSize,
  marketMap,
  space,
  tierMap,
  useApiErrorText,
  useDebouncedValue,
  useFormat,
} from "@superdl/ui";
import { GatedButton } from "@superdl/ui/components";

import {
  type CapacityWarning,
  type MigOption,
  type SkuAdminOut,
  type SkuPlacement,
  useCreateSku,
  useGpuModelAggregates,
  useSkuCapacityPreview,
  useSkuPlacement,
  useUpdateSku,
} from "../../api";
import { HelpLink } from "../../components/HelpLink";
import { useSkuName } from "../../lib/skuName";
import { useLeaveGuard } from "../../lib/useLeaveGuard";
import {
  buildSkuCreate,
  buildSkuUpdate,
  type CardContext,
  cardOptions,
  CPU_CARD,
  CPU_CONTEXT,
  MAX_SHARES,
  NEW_SPEC_DEFAULTS,
  previewParams,
  sharePctBounds,
  sharesExceedCard,
  type SkuFormValues,
  skuToFormValues,
  vramOfModelName,
} from "./-skuForm";

type T = ReturnType<typeof useTranslation<["admin", "shared"]>>["t"];

const ADVANCED_FIELDS = new Set(["display_model", "gpu_cores_pct"]);
const NUMBER_WIDTH = 128;
/** Width of the three configuration inputs, which share one row. */
const CONFIG_WIDTH = 116;
/** Lines text up with the 32px controls beside it. */
const INLINE: CSSProperties = { lineHeight: "32px" };

function blockedText(t: T, code: SkuPlacement["blocked"]): string | undefined {
  switch (code) {
    case "model_unknown":
      return t("skus.blocked.modelUnknown");
    case "passthrough_unsupported":
      return t("skus.blocked.noDedicated");
    case "needs_vram":
      return t("skus.blocked.needsVram");
    default:
      return undefined;
  }
}

function warnText(t: T, w: CapacityWarning): string {
  switch (w.code) {
    case "unrecognized_model":
      return t("skus.warn.modelUnknown");
    case "no_ready_node":
      return t("skus.warn.noNode");
    case "vram_exceeds_node":
      return t("skus.warn.vramOver", {
        vram: Number(w.params?.vram_gb ?? 0),
        card: Number(w.params?.node_vram_gb ?? 0),
      });
    case "tier_blocked":
      return t("skus.blocked.noDedicated");
    case "mig_layout_pending":
      return t("skus.warn.slicePending");
    case "mig_layout_conflict":
      return t("skus.warn.sliceConflict");
  }
}

/** "10G (7 per card)"; slices of the same size also say their compute share. */
function sliceLabel(t: T, option: MigOption, all: readonly MigOption[]): string {
  const params = { vram: option.vram_gb, n: option.slices_per_gpu, pct: option.gpu_cores_pct };
  const twin = all.some((o) => o.profile !== option.profile && o.vram_gb === option.vram_gb);
  return twin ? t("skus.sliceOptionCompute", params) : t("skus.sliceOption", params);
}

function advancedFailed(error: unknown): boolean {
  const fields = (error as { errorFields?: { name: (string | number)[] }[] }).errorFields ?? [];
  return fields.some((f) => ADVANCED_FIELDS.has(String(f.name[0])));
}

export function SkuDrawerForm({
  editing,
  onClose,
  onSaved,
}: {
  /** "new" = create; null = closed */
  editing: SkuAdminOut | "new" | null;
  onClose: () => void;
  /** After a successful save; list = the new spec is to be listed at once. */
  onSaved: (sku: SkuAdminOut, list: boolean) => void;
}) {
  const { t } = useTranslation(["admin", "shared"]);
  const errText = useApiErrorText();
  const { currencySymbol, minorUnits } = useFormat();
  const { message } = App.useApp();
  const skuName = useSkuName();
  const [form] = Form.useForm<SkuFormValues>();
  const record = editing !== null && editing !== "new" ? editing : null;
  const isNew = editing === "new";
  const editingKey = editing === null ? null : record ? String(record.id) : "new";
  const [dirtyKey, setDirtyKey] = useState<string | null>(null);
  const [advancedOpen, setAdvancedOpen] = useState(false);
  const [intent, setIntent] = useState<"save" | "list" | null>(null);
  const leave = useLeaveGuard(dirtyKey !== null && dirtyKey === editingKey);
  const closeNow = () => {
    setDirtyKey(null);
    setAdvancedOpen(false);
    onClose();
  };
  const handleClose = () => leave.confirmLeave(closeNow);

  const { data: aggregates } = useGpuModelAggregates({ enabled: editing !== null });
  const cards = useMemo(() => cardOptions(aggregates ?? []), [aggregates]);

  useEffect(() => {
    if (editing === null) return;
    form.resetFields();
    form.setFieldsValue(editing === "new" ? NEW_SPEC_DEFAULTS : skuToFormValues(editing));
  }, [editing, form]);

  const watched = Form.useWatch([], { form, preserve: true }) as Partial<SkuFormValues> | undefined;
  const values = useMemo(() => watched ?? {}, [watched]);
  const isCpu = values.card === CPU_CARD;
  const model = values.card && !isCpu ? values.card : null;
  const shared = model !== null && values.tier === "shared";
  const placement = useSkuPlacement(model && values.tier ? { tier: values.tier, gpu_model: model } : null);
  const mig = placement.data?.mig ?? null;
  const lockedSlice = mig?.layout_locked ? mig.layout_profile : null;
  const clusterVram = cards.find((c) => c.model === model)?.vramGb ?? 0;
  const recordVram = record?.tier === "dedicated" ? record.vram_gb : 0;
  const card = useMemo<CardContext | null>(() => {
    if (isCpu) return CPU_CONTEXT;
    if (!model || !placement.data) return null;
    return {
      vramGb: clusterVram || recordVram || vramOfModelName(model),
      slices: placement.data.mig?.options ?? null,
    };
  }, [isCpu, model, placement.data, clusterVram, recordVram]);
  const splitCard = shared && card?.slices === null ? card : null;
  const split = splitCard !== null;
  const vramMissing = model !== null && values.tier === "dedicated" && card !== null && card.vramGb === 0;
  const blocked = blockedText(t, placement.data?.blocked) ?? (vramMissing ? t("skus.blocked.needsVram") : undefined);
  const typeHelp =
    blocked ?? (placement.isError ? errText(placement.error, t("common.loadFailed", { ns: "shared" })) : undefined);
  const ready = card !== null && !blocked;

  useEffect(() => {
    if (isNew && lockedSlice && form.getFieldValue("slice") !== lockedSlice)
      form.setFieldsValue({ slice: lockedSlice });
  }, [isNew, lockedSlice, form]);

  const params = useMemo(() => (editing === null ? null : previewParams(values, card)), [editing, values, card]);
  const debouncedParams = useDebouncedValue(params, 300);
  const preview = useSkuCapacityPreview(params === null ? null : debouncedParams);
  const noStock = params !== null && preview.data?.est_instances === 0;

  const create = useCreateSku();
  const update = useUpdateSku();
  const saving = create.isPending || update.isPending;

  const onCardChange = (next: string) => {
    const tiers = cards.find((c) => c.model === next)?.tiers ?? [];
    form.setFieldsValue({ slice: null, ...(tiers.length === 1 ? { tier: tiers[0] } : {}) });
  };

  const submit = async (list: boolean) => {
    if (card === null) return;
    try {
      await form.validateFields();
    } catch (e) {
      if (advancedFailed(e)) setAdvancedOpen(true);
      return;
    }
    const all = form.getFieldsValue(true) as SkuFormValues;
    setIntent(list ? "list" : "save");
    try {
      if (record) {
        const data = buildSkuUpdate(all, record, card);
        if (Object.keys(data).length > 0) {
          const saved = await update.mutateAsync({ skuId: record.id, data });
          message.success(t("skus.saved"));
          onSaved(saved, false);
        }
      } else {
        const saved = await create.mutateAsync({ data: buildSkuCreate(all, card) });
        if (!list) message.success(t("skus.created"));
        onSaved(saved, list);
      }
      closeNow();
    } catch (e) {
      message.error(errText(e, t(record ? "common.saveFailed" : "common.createFailed")));
    } finally {
      setIntent(null);
    }
  };

  const required = { required: true, message: t("skus.required") };
  const cardSelectOptions = [
    ...cards.map((c) => ({ value: c.model, label: t("skus.cardOption", { model: c.model, n: c.total }) })),
    ...(model && !cards.some((c) => c.model === model) ? [{ value: model, label: model }] : []),
    { value: CPU_CARD, label: t("skus.cardCpu") },
  ];
  const sliceVram = card?.slices?.find((o) => o.profile === values.slice)?.vram_gb;
  const shareVram = card?.slices ? sliceVram : values.share_vram_gb;
  const shownAs =
    model && values.tier && (!shared || shareVram)
      ? skuName({
          tier: values.tier,
          gpu_model: model,
          display_model: values.display_model?.trim(),
          vram_gb: shareVram,
        })
      : "—";
  const shares = values.shares_per_gpu ?? 0;
  const pctBounds = shares > 0 ? sharePctBounds(shares) : null;
  const perUnit = isCpu ? t("skus.perHour") : shared ? t("skus.perShareHour") : t("skus.perCardHour");

  let share: ReactNode = null;
  if (shared && card === null) {
    share = placement.isError ? null : <Spin size="small" />;
  } else if (shared && card?.slices) {
    const slices = card.slices;
    share = (
      <Space align="start" size={space.md}>
        <Form.Item
          name="slice"
          rules={[{ required: true, message: t("skus.sliceRequired") }]}
          extra={lockedSlice ? t("skus.sliceLocked") : undefined}
        >
          <Select
            style={{ width: 240 }}
            disabled={record?.status === "on"}
            placeholder={t("skus.slicePlaceholder")}
            options={slices.map((o) => ({
              value: o.profile,
              label: sliceLabel(t, o, slices),
              disabled: lockedSlice !== null && o.profile !== lockedSlice,
            }))}
          />
        </Form.Item>
        <span style={INLINE}>
          <HelpLink topic="skus.share">{t("skus.helpShare")}</HelpLink>
        </span>
      </Space>
    );
  } else if (splitCard) {
    share = (
      <Space align="start" size={space.md} wrap>
        <Form.Item name="share_vram_gb" rules={[required]}>
          <InputNumber
            min={1}
            precision={0}
            suffix={t("skus.vramSuffix")}
            aria-label={t("skus.shareVram")}
            style={{ width: NUMBER_WIDTH }}
          />
        </Form.Item>
        <Form.Item
          name="shares_per_gpu"
          dependencies={["share_vram_gb"]}
          rules={[
            required,
            {
              validator: () =>
                sharesExceedCard(form.getFieldsValue(true) as SkuFormValues, splitCard)
                  ? Promise.reject(new Error(t("skus.shareOver", { vram: splitCard.vramGb })))
                  : Promise.resolve(),
            },
          ]}
        >
          <InputNumber
            min={1}
            max={MAX_SHARES}
            precision={0}
            prefix={t("skus.sharesPrefix")}
            suffix={t("skus.unitShare")}
            aria-label={t("skus.shares")}
            style={{ width: NUMBER_WIDTH }}
          />
        </Form.Item>
        <span style={INLINE}>
          <HelpLink topic="skus.share">{t("skus.helpShare")}</HelpLink>
        </span>
      </Space>
    );
  }

  return (
    <>
      <Drawer
        title={record ? t("skus.editTitle", { name: skuName(record) }) : t("skus.new")}
        open={editing !== null}
        onClose={handleClose}
        size={drawerWidth.lg}
        footer={
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: space.md }}>
            {isNew ? (
              <HelpLink topic="skus.new">{t("skus.helpNew")}</HelpLink>
            ) : (
              <HelpLink topic="skus.price">{t("skus.helpPrice")}</HelpLink>
            )}
            <Space>
              <Button onClick={handleClose}>{t("common.cancel", { ns: "shared" })}</Button>
              {isNew ? (
                <>
                  <Button
                    disabled={!ready || intent === "list"}
                    loading={saving && intent === "save"}
                    onClick={() => void submit(false)}
                  >
                    {t("skus.saveOnly")}
                  </Button>
                  <GatedButton
                    type="primary"
                    reason={ready && noStock ? t("skus.cannotListYet") : undefined}
                    disabled={!ready || intent === "save"}
                    loading={saving && intent === "list"}
                    onClick={() => void submit(true)}
                  >
                    {t("skus.saveAndList")}
                  </GatedButton>
                </>
              ) : (
                <Button type="primary" disabled={!ready} loading={saving} onClick={() => void submit(false)}>
                  {t("skus.save")}
                </Button>
              )}
            </Space>
          </div>
        }
      >
        <div style={{ display: "flex", gap: space.xl, alignItems: "flex-start", flexWrap: "wrap" }}>
          <Form
            form={form}
            layout="horizontal"
            labelCol={{ flex: "92px" }}
            labelAlign="start"
            colon={false}
            requiredMark={false}
            style={{ flex: 1, minWidth: 320 }}
            onValuesChange={(changed: Partial<SkuFormValues>) => {
              setDirtyKey(editingKey);
              if ("shares_per_gpu" in changed) form.setFieldsValue({ gpu_cores_pct: null });
            }}
          >
            <Form.Item name="card" label={t("skus.card")} rules={[{ required: true, message: t("skus.cardRequired") }]}>
              <Select
                disabled={!isNew}
                placeholder={t("skus.cardPlaceholder")}
                onChange={onCardChange}
                options={cardSelectOptions}
              />
            </Form.Item>
            {model !== null && (
              <Form.Item
                name="tier"
                label={t("skus.type")}
                validateStatus={typeHelp ? "error" : undefined}
                help={typeHelp}
              >
                <Radio.Group
                  disabled={!isNew}
                  options={[
                    { value: "dedicated", label: t(tierMap.dedicated.labelKey) },
                    { value: "shared", label: t(tierMap.shared.labelKey) },
                  ]}
                />
              </Form.Item>
            )}
            {share !== null && (
              <Form.Item label={t("skus.share")} style={{ marginBottom: 0 }}>
                {share}
              </Form.Item>
            )}
            <Form.Item label={t("skus.config")} style={{ marginBottom: 0 }}>
              <Space align="start" size={space.sm} wrap>
                <Form.Item name="vcpu" rules={[required]}>
                  <InputNumber
                    min={1}
                    precision={0}
                    suffix={t("skus.vcpuSuffix")}
                    aria-label={t("skus.vcpu")}
                    style={{ width: CONFIG_WIDTH }}
                  />
                </Form.Item>
                <Form.Item name="mem_gb" rules={[required]}>
                  <InputNumber
                    min={1}
                    precision={0}
                    suffix={t("skus.memSuffix")}
                    aria-label={t("skus.mem")}
                    style={{ width: CONFIG_WIDTH }}
                  />
                </Form.Item>
                <Form.Item name="disk_gb" rules={[required]}>
                  <InputNumber
                    min={10}
                    precision={0}
                    suffix={t("skus.diskSuffix")}
                    aria-label={t("skus.disk")}
                    style={{ width: CONFIG_WIDTH }}
                  />
                </Form.Item>
              </Space>
            </Form.Item>
            <Form.Item
              name="price_hourly"
              label={t("skus.price")}
              rules={[
                required,
                {
                  validator: (_, v: string | null) =>
                    v == null || v === "" || Number(v) > 0
                      ? Promise.resolve()
                      : Promise.reject(new Error(t("skus.pricePositive"))),
                },
              ]}
            >
              <InputNumber
                stringMode
                min="0"
                precision={minorUnits}
                step={(10 ** -minorUnits).toFixed(minorUnits)}
                prefix={currencySymbol || undefined}
                suffix={perUnit}
                style={{ width: 220 }}
              />
            </Form.Item>
            {model !== null && (
              <Form.Item name="max_gpus_per_instance" label={t("skus.maxPerInstance")} rules={[required]}>
                <InputNumber
                  min={1}
                  max={8}
                  precision={0}
                  suffix={shared ? t("skus.unitShare") : t("skus.unitCard")}
                  style={{ width: NUMBER_WIDTH }}
                />
              </Form.Item>
            )}
            <Form.Item label={t("skus.saleModes")}>
              <Space size={space.lg} wrap>
                <Checkbox checked disabled>
                  {t(marketMap.on_demand.labelKey)}
                </Checkbox>
                <Form.Item name="period_enabled" valuePropName="checked" noStyle>
                  <Checkbox>{t(marketMap.subscription.labelKey)}</Checkbox>
                </Form.Item>
                <Form.Item name="spot_enabled" valuePropName="checked" noStyle>
                  <Checkbox>{t(marketMap.spot.labelKey)}</Checkbox>
                </Form.Item>
              </Space>
            </Form.Item>
            {model !== null && (
              <Collapse
                ghost
                size="small"
                activeKey={advancedOpen ? ["advanced"] : []}
                onChange={(keys) => setAdvancedOpen(keys.length > 0)}
                items={[
                  {
                    key: "advanced",
                    label: t("skus.advanced"),
                    forceRender: true,
                    children: (
                      <>
                        <Form.Item name="display_model" label={t("skus.displayModel")} rules={[{ max: 32 }]}>
                          <Input allowClear placeholder={model} />
                        </Form.Item>
                        {split && pctBounds && (
                          <Form.Item label={t("skus.computePerShare")} style={{ marginBottom: 0 }}>
                            <Space align="start" size={space.md}>
                              <Form.Item
                                name="gpu_cores_pct"
                                rules={[
                                  {
                                    validator: (_, v: number | null) =>
                                      v == null || (v >= pctBounds.min && v <= pctBounds.max)
                                        ? Promise.resolve()
                                        : Promise.reject(new Error(t("skus.pctRange", pctBounds))),
                                  },
                                ]}
                              >
                                <InputNumber
                                  min={1}
                                  max={100}
                                  precision={0}
                                  suffix="%"
                                  placeholder={String(pctBounds.fallback)}
                                  style={{ width: NUMBER_WIDTH }}
                                />
                              </Form.Item>
                              <Typography.Text type="secondary" style={INLINE}>
                                {t("skus.computeTotal", {
                                  total: shares * (values.gpu_cores_pct ?? pctBounds.fallback),
                                })}
                              </Typography.Text>
                            </Space>
                          </Form.Item>
                        )}
                        <Form.Item label={t("skus.shownAs")} style={{ marginBottom: 0 }}>
                          {shownAs}
                        </Form.Item>
                      </>
                    ),
                  },
                ]}
              />
            )}
          </Form>
          <Card
            size="small"
            title={t("skus.estimate")}
            style={{ width: 216, flexShrink: 0, position: "sticky", top: 0 }}
          >
            {params === null ? (
              <Typography.Text type="secondary">{t("skus.estimatePending")}</Typography.Text>
            ) : preview.data ? (
              <>
                <div style={{ fontSize: fontSize.kpi, fontWeight: 600, lineHeight: 1.2 }}>
                  {isCpu
                    ? t("skus.estInstances", { n: preview.data.est_instances })
                    : shared
                      ? t("skus.estShares", { n: preview.data.est_instances })
                      : t("skus.estCards", { n: preview.data.est_instances })}
                </div>
                <Typography.Text type="secondary">
                  {isCpu
                    ? t("skus.estSubCpu", { nodes: preview.data.matching_nodes })
                    : t("skus.estSub", { nodes: preview.data.matching_nodes, gpus: preview.data.ready_gpus })}
                </Typography.Text>
                {preview.data.warnings.map((w) => (
                  <Typography.Text key={w.code} type="warning" style={{ display: "block", marginTop: space.sm }}>
                    {warnText(t, w)}
                  </Typography.Text>
                ))}
              </>
            ) : preview.isError ? (
              <Typography.Text type="danger">
                {errText(preview.error, t("common.loadFailed", { ns: "shared" }))}
              </Typography.Text>
            ) : (
              <Spin size="small" />
            )}
          </Card>
        </div>
      </Drawer>
      {leave.modal}
    </>
  );
}

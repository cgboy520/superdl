/** Service deploy form: one card of labelled rows (spec, count, billing, container, data disk, service, more settings) beside the order summary. */

import { DownOutlined, RightOutlined } from "@ant-design/icons";
import { isApiError, type DiskOut, type SkuMarketOut } from "@superdl/api-client";
import {
  billingUnits,
  compareAmounts,
  controlWidth,
  diskDailyEstimate,
  formatDate,
  idemKeyOf,
  isBillingPeriod,
  marketMap,
  mulPrice,
  PERIOD_HOURS,
  periodMap,
  POLL,
  space,
  useApiErrorText,
  useFormat,
} from "@superdl/ui";
import { DataErrorAlert, GatedButton, PageContainer, scrollToSection, useConfirm } from "@superdl/ui/components";
import { createFileRoute, Link, useNavigate } from "@tanstack/react-router";
import { Alert, App, Button, Card, Checkbox, Input, Space } from "antd";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import { useCreateDisk, useCreateService } from "../api/mutations";
import { useDisks, usePolicies, useSkus, useWallet } from "../api/queries";
import { BillingModeChips, type BillingMode } from "../components/billingMode";
import { useConsentGate } from "../components/ConsentGate";
import { FormRow, FormRows } from "../components/create/FormRow";
import { GpuCountChips, gpuCountOptions, SkuPicker } from "../components/create/SkuPicker";
import { SshKeyPicker } from "../components/create/SshKeyPicker";
import { DataDiskField, hasDataDisk, type DiskMode } from "../components/create/StorageCard";
import { MissingList, OrderLayout, OrderSummary, type OrderRow } from "../components/OrderSummary";
import { periodQuoteOf, usePeriodDiscounts } from "../components/periodBilling";
import { ContainerFields } from "../components/services/ContainerCard";
import { PublicAccessFields } from "../components/services/PublicAccessCard";
import { spotPriceOf, useSpotPolicy } from "../components/spotBilling";
import { HelpLink } from "../features/help/HelpLink";
import { parseDeployDeepLink } from "../lib/deployLink";
import { DEFAULT_MOUNT_PATH, defaultDiskName } from "../lib/disks";
import { requireAuth } from "../lib/guard";
import {
  commandToList,
  envEntriesOf,
  envRowIssue,
  isPinnedImageRef,
  RESERVED_SERVICE_PORTS,
  type ArgRow,
  type EnvRow,
} from "../lib/serviceSpec";
import { useDetour } from "../lib/useDetour";
import { useLeaveGuard } from "../lib/useLeaveGuard";
import { useRealName } from "../lib/useRealName";
import { useSkuTitle } from "../lib/useSkuTitle";

export const Route = createFileRoute("/_console/services_/new")({
  validateSearch: parseDeployDeepLink,
  beforeLoad: requireAuth,
  component: DeployPage,
});

/** Row ids the "still missing" links scroll to, in fill-in order. */
const ROW_IDS = ["row-spec", "row-container", "row-access", "row-more"] as const;

/** What a detour keeps of the form: never the command, arguments or environment variables, which may hold secrets. */
interface ServiceDraft {
  name: string;
  skuId: number | undefined;
  gpuCount: number;
  billingMode: BillingMode;
  periodCount: number;
  image: string;
  diskMode: DiskMode;
  newDiskName: string;
  newDiskGb: number | undefined;
  servicePort: number | null;
  healthPath: string;
  requireApiKey: boolean;
  withSsh: boolean;
  keyIds: number[];
}

function DeployPage() {
  const { t } = useTranslation(["web", "shared"]);
  const { t: tErr } = useTranslation("errors");
  const fmt = useFormat();
  const { formatHourlyPrice } = fmt;
  const skuTitle = useSkuTitle();
  const {
    sku_id: skuFromUrl,
    gpus: gpusFromUrl,
    period: periodFromUrl,
    market: marketFromUrl,
    count: countFromUrl,
    draft: fromDetour,
  } = Route.useSearch();
  const detour = useDetour<ServiceDraft>("web-service-new", fromDetour === true);
  const { restored } = detour;
  const navigate = useNavigate();
  const { message } = App.useApp();
  const confirm = useConfirm();

  const skusQ = useSkus({ refetchInterval: POLL.steady });
  const { data: skus } = skusQ;
  const { data: disks } = useDisks();
  const walletQ = useWallet();
  const { data: wallet } = walletQ;
  const { data: policies } = usePolicies();
  const { missing: unverified } = useRealName();
  const discounts = usePeriodDiscounts();
  const spotPolicy = useSpotPolicy();

  const [untouched] = useState(() => ({
    skuId: skuFromUrl,
    gpuCount: gpusFromUrl ?? 1,
    billingMode: periodFromUrl ?? (marketFromUrl === "spot" ? ("spot" as const) : ("on_demand" as const)),
    periodCount: countFromUrl ?? 1,
    newDiskName: defaultDiskName(),
  }));
  const [name, setName] = useState(restored.name ?? "");
  const [skuId, setSkuId] = useState(restored.skuId ?? untouched.skuId);
  const [gpuCount, setGpuCount] = useState(restored.gpuCount ?? untouched.gpuCount);
  const [billingMode, setBillingMode] = useState<BillingMode>(restored.billingMode ?? untouched.billingMode);
  const [periodCount, setPeriodCount] = useState(restored.periodCount ?? untouched.periodCount);
  const [image, setImage] = useState(restored.image ?? "");
  const [command, setCommand] = useState("");
  const [argRows, setArgRows] = useState<ArgRow[]>([]);
  const [envRows, setEnvRows] = useState<EnvRow[]>([]);
  const [diskMode, setDiskMode] = useState<DiskMode>(restored.diskMode ?? "none");
  const [newDiskName, setNewDiskName] = useState(restored.newDiskName ?? untouched.newDiskName);
  const [newDiskGb, setNewDiskGb] = useState(restored.newDiskGb);
  const [servicePort, setServicePort] = useState(restored.servicePort ?? null);
  const [healthPath, setHealthPath] = useState(restored.healthPath ?? "");
  const [requireApiKey, setRequireApiKey] = useState(restored.requireApiKey ?? true);
  const [withSsh, setWithSsh] = useState(restored.withSsh ?? false);
  const [keyIds, setKeyIds] = useState(restored.keyIds ?? []);
  const [submitting, setSubmitting] = useState(false);
  const [moreOpen, setMoreOpen] = useState(Boolean(restored.name) || restored.withSsh === true);
  const [submitted, setSubmitted] = useState(false);
  const [noCapacity, setNoCapacity] = useState(false);
  const [diskCreatedButFailed, setDiskCreatedButFailed] = useState(false);
  const [formNonce] = useState(() => crypto.randomUUID());
  const [mountedAt] = useState(() => Date.now());

  const runtimeFilled =
    command.trim() !== "" ||
    argRows.some((r) => r.value.trim() !== "") ||
    envRows.some((r) => r.name.trim() !== "" || r.value.trim() !== "");
  const formDirty =
    name.trim() !== "" ||
    skuId !== untouched.skuId ||
    gpuCount !== untouched.gpuCount ||
    billingMode !== untouched.billingMode ||
    periodCount !== untouched.periodCount ||
    image.trim() !== "" ||
    runtimeFilled ||
    diskMode !== "none" ||
    newDiskName !== untouched.newDiskName ||
    newDiskGb != null ||
    servicePort != null ||
    healthPath.trim() !== "" ||
    !requireApiKey ||
    withSsh ||
    keyIds.length > 0;
  const leave = useLeaveGuard(formDirty);

  const leaveFor = (to: "verify" | "topUp") => {
    const go = () => {
      leave.bypass();
      detour.leaveFor(to, {
        name,
        skuId,
        gpuCount,
        billingMode,
        periodCount,
        image,
        diskMode,
        newDiskName,
        newDiskGb,
        servicePort,
        healthPath,
        requireApiKey,
        withSsh,
        keyIds,
      });
    };
    if (!runtimeFilled) {
      go();
      return;
    }
    confirm({
      title: t("services.form.detourTitle"),
      consequences: [t("services.form.detourBody")],
      okText: t("services.form.detourOk"),
      cancelText: t("create.cancel"),
      onOk: go,
    });
  };

  const errText = useApiErrorText();
  const createService = useCreateService({
    silentError: true,
    onSuccess: (svc) => {
      message.success(t("services.deploying", { name: svc.name }));
      detour.clear();
      leave.bypass();
      void navigate({ to: "/services/$slug", params: { slug: svc.slug } });
    },
  });
  const createDisk = useCreateDisk();

  const sku: SkuMarketOut | undefined = (skus ?? []).find((s) => s.id === skuId);
  const isCpu = sku?.tier === "cpu";
  const diskGbValue = newDiskGb ?? policies?.disk_min_gb ?? 100;
  const gpus = isCpu ? 0 : gpuCount;
  const priceUnits = isCpu ? 1 : gpuCount;
  const periodBlocked = sku != null && !sku.period_enabled;
  const spotBlocked = sku == null || !sku.spot_enabled || spotPolicy == null;
  const mode: BillingMode =
    (periodBlocked && isBillingPeriod(billingMode)) || (spotBlocked && billingMode === "spot")
      ? "on_demand"
      : billingMode;
  const isSpot = mode === "spot";
  const period = isBillingPeriod(mode) ? mode : null;
  const unitHourly = sku ? ((isSpot ? spotPriceOf(sku.price_hourly, spotPolicy) : null) ?? sku.price_hourly) : null;
  const hourlyTotal = unitHourly ? mulPrice(unitHourly, priceUnits) : null;
  const quote =
    sku && period
      ? periodQuoteOf(sku.price_hourly, { units: billingUnits(gpus), period, periodCount }, discounts)
      : undefined;
  const expiresAt = period ? new Date(mountedAt + PERIOD_HOURS[period] * periodCount * 3_600_000).toISOString() : null;
  const diskPriceGbMonth = policies?.disk_price_gb_month;
  const creatingDisk = diskMode === "new" && !hasDataDisk(disks);
  const diskDaily =
    diskPriceGbMonth === undefined || !creatingDisk
      ? undefined
      : diskDailyEstimate(diskPriceGbMonth, diskGbValue, fmt.minorUnits === 0 ? 0 : 2);
  const needAmount = period ? quote?.amount : hourlyTotal;
  const balanceReady = wallet != null && (!period || quote != null);
  const enough = balanceReady && needAmount != null && compareAmounts(wallet.balance, needAmount) >= 0;

  const imageRef = image.trim();
  const envEntries = envEntriesOf(envRows);
  const envDict = Object.fromEntries(envEntries.map((r) => [r.name, r.value]));
  const envSecretKeys = envEntries.filter((r) => r.secret).map((r) => r.name);
  const commandList = commandToList(command);
  const argList = argRows.map((r) => r.value.trim()).filter((v) => v !== "");

  /** The first issue of each row group, in fill-in order: the disabled primary button's tooltip and the "still missing" links. */
  const sectionIssues: (string | null)[] = [
    sku ? null : t("services.form.specNeeded"),
    (() => {
      if (!imageRef) return t("services.form.needsImage");
      if (!isPinnedImageRef(imageRef)) return tErr("orchestrator.imageRefNotPinned");
      const bad = envRows.map((r) => envRowIssue(r, envRows)).find((e) => e != null);
      if (bad === "invalid") return t("services.form.envNameInvalid");
      if (bad === "reserved") return t("services.form.envNameReserved");
      if (bad === "duplicate") return t("services.form.envNameDuplicate");
      return null;
    })(),
    (() => {
      if (servicePort == null) return t("services.form.portRequired");
      if (RESERVED_SERVICE_PORTS.includes(servicePort)) return t("services.form.portReserved");
      if (healthPath.trim() !== "" && !healthPath.trim().startsWith("/")) {
        return t("services.form.healthPathSlash");
      }
      return null;
    })(),
    withSsh && keyIds.length === 0 ? t("services.form.needsKey") : null,
  ];
  const firstIssueIndex = sectionIssues.findIndex((i) => i != null);
  const firstIssue = firstIssueIndex >= 0 ? sectionIssues[firstIssueIndex] : null;
  const canSubmit = firstIssue == null;

  const scrollTo = (i: number) => {
    const id = ROW_IDS[i];
    if (id === "row-more") setMoreOpen(true);
    if (id) scrollToSection(id);
  };

  const onCancel = () =>
    leave.confirmLeave(() => {
      leave.bypass();
      void navigate({ to: "/services" });
    });

  const doCreate = async () => {
    if (!sku || !imageRef || servicePort == null) return;
    setSubmitting(true);
    const idempotencyKey = idemKeyOf("svc", [
      formNonce,
      sku.id,
      gpus,
      mode,
      period ? periodCount : null,
      imageRef,
      (withSsh ? [...keyIds].sort((a, b) => a - b) : []).join(","),
      name.trim() || null,
      creatingDisk ? 1 : 0,
      creatingDisk ? newDiskName.trim() : null,
      creatingDisk ? diskGbValue : null,
      servicePort,
      commandList.join(" "),
      argList.join(" "),
      JSON.stringify(envDict),
      envSecretKeys.join(","),
      healthPath.trim(),
      String(requireApiKey),
      String(withSsh),
    ]);
    try {
      setNoCapacity(false);
      let createdDisk: DiskOut | null = null;
      if (creatingDisk) {
        try {
          createdDisk = await createDisk.mutateAsync({
            body: {
              name: newDiskName.trim() || defaultDiskName(),
              size_gb: diskGbValue,
              mount_path: DEFAULT_MOUNT_PATH,
            },
            idempotencyKey,
          });
        } catch {
          return;
        }
      }
      try {
        await createService.mutateAsync({
          body: {
            sku_id: sku.id,
            gpu_count: gpus,
            image_ref: imageRef,
            ssh_key_ids: withSsh ? keyIds : [],
            name: name.trim() || null,
            ...(period
              ? { market: "subscription" as const, period, period_count: periodCount }
              : isSpot
                ? { market: "spot" as const }
                : {}),
            container_command: commandList.length > 0 ? commandList : null,
            container_args: argList.length > 0 ? argList : null,
            env: envEntries.length > 0 ? envDict : null,
            env_secret_keys: envSecretKeys.length > 0 ? envSecretKeys : null,
            service_port: servicePort,
            health_path: healthPath.trim() || null,
            require_api_key: requireApiKey,
            with_ssh: withSsh,
          },
          idempotencyKey,
        });
      } catch (err) {
        if (isApiError(err) && err.code === "NO_CAPACITY") {
          setNoCapacity(true);
        } else {
          message.error(errText(err));
        }
        if (createdDisk) setDiskCreatedButFailed(true);
      }
    } finally {
      setSubmitting(false);
    }
  };

  const submitLabel = period ? t("services.payAndDeploy") : t("services.deploy");
  const pending = submitting || createService.isPending;
  const gate = useConsentGate({
    spot: isSpot,
    spotPolicy,
    confirmLabel: t("consent.spotConfirmDeploy"),
    loading: pending,
    onProceed: () => doCreate(),
  });

  const orderRows: OrderRow[] = [
    ...(diskDaily !== undefined
      ? [{ label: t("create.diskRow"), value: t("common.dailyApprox", { amount: fmt.formatMoney(diskDaily) }) }]
      : []),
    ...(period ? [{ label: t("create.expiresAtLabel"), value: formatDate(expiresAt) }] : []),
  ];
  const saved = quote && compareAmounts(quote.discountAmount, "0") > 0 ? quote.discountAmount : null;

  const form = (
    <Card styles={{ body: { paddingBlock: space.sm } }}>
      <FormRows>
        <FormRow id={ROW_IDS[0]} label={t("create.specRow")} required error={submitted ? sectionIssues[0] : null}>
          <SkuPicker
            skus={skus}
            isLoading={skusQ.isLoading}
            isError={skusQ.isError}
            onRetry={() => void skusQ.refetch()}
            value={skuId}
            onChange={(s) => {
              setSkuId(s.id);
              setNoCapacity(false);
            }}
            cards={priceUnits}
          />
        </FormRow>
        {sku && gpuCountOptions(sku).length > 1 && (
          <FormRow label={t("create.qtyRow")}>
            <GpuCountChips sku={sku} value={gpuCount} onChange={setGpuCount} />
          </FormRow>
        )}
        {sku && (
          <FormRow label={t("create.billingRow")}>
            <BillingModeChips
              value={mode}
              onChange={setBillingMode}
              periodEnabled={!periodBlocked}
              spotEnabled={sku.spot_enabled}
              count={periodCount}
              onCountChange={setPeriodCount}
              spotNote={t("services.form.spotNote")}
            />
          </FormRow>
        )}
        <FormRow id={ROW_IDS[1]} label={t("services.form.containerRow")} required>
          <ContainerFields
            image={image}
            onImage={setImage}
            command={command}
            onCommand={setCommand}
            argRows={argRows}
            onArgRows={setArgRows}
            envRows={envRows}
            onEnvRows={setEnvRows}
            {...(sku?.archs ? { archs: sku.archs } : {})}
          />
        </FormRow>
        <FormRow label={t("create.diskRow")}>
          <DataDiskField mode={diskMode} onModeChange={setDiskMode} newGb={diskGbValue} onNewGbChange={setNewDiskGb} />
        </FormRow>
        <FormRow id={ROW_IDS[2]} label={t("services.form.accessRow")} required>
          <PublicAccessFields
            port={servicePort}
            onPort={setServicePort}
            healthPath={healthPath}
            onHealthPath={setHealthPath}
            requireApiKey={requireApiKey}
            onRequireApiKey={setRequireApiKey}
          />
        </FormRow>
        <div id={ROW_IDS[3]}>
          <Button
            type="link"
            style={{ paddingInline: 0 }}
            icon={moreOpen ? <DownOutlined /> : <RightOutlined />}
            aria-expanded={moreOpen}
            onClick={() => setMoreOpen((v) => !v)}
          >
            {t("create.more")}
          </Button>
          {moreOpen && (
            <div style={{ display: "flex", flexDirection: "column", gap: space.md, marginTop: space.md }}>
              <FormRow label={t("services.form.nameLabel")}>
                <Input
                  placeholder={t("services.form.namePlaceholder")}
                  maxLength={64}
                  aria-label={t("services.form.nameLabel")}
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                  style={{ maxWidth: controlWidth.lg }}
                />
              </FormRow>
              <FormRow label={t("create.sshRow")} error={sectionIssues[3]}>
                <Space orientation="vertical" size={space.sm} style={{ width: "100%" }}>
                  <Checkbox
                    checked={withSsh}
                    onChange={(e) => setWithSsh(e.target.checked)}
                    style={{ lineHeight: "32px" }}
                  >
                    {t("services.form.withSsh")}
                  </Checkbox>
                  {withSsh && <SshKeyPicker value={keyIds} onChange={setKeyIds} />}
                </Space>
              </FormRow>
              {creatingDisk && (
                <FormRow label={t("create.diskNameLabel")}>
                  <Input
                    maxLength={64}
                    aria-label={t("create.diskNameLabel")}
                    value={newDiskName}
                    onChange={(e) => setNewDiskName(e.target.value)}
                    style={{ maxWidth: controlWidth.lg }}
                  />
                </FormRow>
              )}
            </div>
          )}
        </div>
      </FormRows>
    </Card>
  );

  const notices = [
    walletQ.isError && <DataErrorAlert key="wallet" onRetry={() => void walletQ.refetch()} />,
    diskCreatedButFailed && (
      <Alert
        key="disk"
        type="warning"
        showIcon
        title={t("services.form.diskCreatedButDeployFailed")}
        action={
          <Link to="/storage">
            <Button size="small">{t("create.goStorage")}</Button>
          </Link>
        }
      />
    ),
    noCapacity && <Alert key="capacity" type="warning" showIcon title={t("copy.noCapacityGuide")} />,
    sku && !canSubmit && (
      <MissingList
        key="missing"
        items={sectionIssues.flatMap((issue, i) =>
          issue ? [{ key: ROW_IDS[i] ?? String(i), label: issue, onClick: () => scrollTo(i) }] : [],
        )}
      />
    ),
  ];

  const action = (block: boolean) => (
    <span onClickCapture={() => setSubmitted(true)} style={block ? { display: "block" } : undefined}>
      {walletQ.isError ? (
        <GatedButton type="primary" size="large" block={block} reason={t("services.form.walletQueryFailedRetry")}>
          {submitLabel}
        </GatedButton>
      ) : unverified ? (
        <Button type="primary" danger size="large" block={block} onClick={() => leaveFor("verify")}>
          {t("create.unverifiedGoVerify")}
        </Button>
      ) : !sku ? (
        <GatedButton type="primary" size="large" block={block} reason={t("services.form.specNeeded")}>
          {submitLabel}
        </GatedButton>
      ) : !balanceReady ? (
        <Button type="primary" size="large" block={block} loading disabled>
          {submitLabel}
        </Button>
      ) : enough ? (
        <GatedButton
          type="primary"
          size="large"
          block={block}
          reason={canSubmit ? undefined : firstIssue}
          loading={pending}
          onClick={gate.submit}
        >
          {submitLabel}
        </GatedButton>
      ) : (
        <Button type="primary" danger size="large" block={block} onClick={() => leaveFor("topUp")}>
          {t("create.notEnoughGoRecharge")}
        </Button>
      )}
    </span>
  );

  return (
    <PageContainer
      title={t("services.deploy")}
      back={{ label: t("services.backToList"), onClick: onCancel }}
      extra={<HelpLink topic="services">{t("services.form.help")}</HelpLink>}
    >
      <OrderLayout
        form={form}
        summary={
          <OrderSummary
            title={
              !sku
                ? t("create.orderNoSpec")
                : isCpu
                  ? skuTitle(sku)
                  : t("create.orderTitle", { spec: skuTitle(sku), n: gpuCount })
            }
            mode={t(period ? periodMap[period].labelKey : marketMap[isSpot ? "spot" : "on_demand"].labelKey)}
            price={
              period
                ? quote
                  ? fmt.formatPeriodPrice(quote.amount, period, periodCount)
                  : "—"
                : hourlyTotal
                  ? formatHourlyPrice(hourlyTotal)
                  : "—"
            }
            priceNote={
              saved
                ? t("create.saved", { amount: fmt.formatMoney(saved) })
                : isSpot && spotPolicy
                  ? t("create.spotPriceNote", { discount: fmt.formatSpotDiscount(spotPolicy.discountPct) })
                  : undefined
            }
            rows={orderRows}
            balance={wallet?.balance ?? null}
            balanceReady={balanceReady}
            notices={notices}
            action={action}
            footer={<HelpLink topic="billing">{t("market.billingHelp")}</HelpLink>}
          />
        }
      />
      {gate.modal}
      {leave.modal}
    </PageContainer>
  );
}

/** Rent-an-instance form: one card of labelled rows (spec, count, billing, image, data disk, SSH key, more settings) beside the order summary; a new /data disk is created before the instance. */

import { DownOutlined, RightOutlined } from "@ant-design/icons";
import { isApiError, type DiskOut, type InstanceOut } from "@superdl/api-client";
import {
  billingUnits,
  compareAmounts,
  controlWidth,
  diskDailyEstimate,
  fontSize,
  formatDate,
  idemKeyOf,
  isBillingPeriod,
  marketMap,
  mulPrice,
  PERIOD_HOURS,
  periodMap,
  space,
  useApiErrorText,
  useFormat,
} from "@superdl/ui";
import {
  ChipRow,
  DataErrorAlert,
  GatedButton,
  OptionTileGroup,
  PageContainer,
  scrollToSection,
} from "@superdl/ui/components";
import { createFileRoute, Link, useNavigate } from "@tanstack/react-router";
import { Alert, App, Button, Card, Cascader, Input, Skeleton, Space, Typography } from "antd";
import { useMemo, useState } from "react";
import { useTranslation } from "react-i18next";

import { useCreateDisk, useCreateInstance } from "../api/mutations";
import { useDisks, useImages, usePolicies, useSkus, useWallet } from "../api/queries";
import { BillingModeChips, type BillingMode } from "../components/billingMode";
import { useConsentGate } from "../components/ConsentGate";
import { FormRow, FormRows } from "../components/create/FormRow";
import { MyImagePicker } from "../components/create/MyImagePicker";
import { GpuCountChips, gpuCountOptions, SpecLine } from "../components/create/SkuPicker";
import { SshKeyPicker } from "../components/create/SshKeyPicker";
import { DataDiskField, hasDataDisk, type DiskMode } from "../components/create/StorageCard";
import { MissingList, OrderLayout, OrderSummary, type OrderRow } from "../components/OrderSummary";
import { periodQuoteOf, usePeriodDiscounts } from "../components/periodBilling";
import { spotPriceOf, useSpotPolicy } from "../components/spotBilling";
import { HelpLink } from "../features/help/HelpLink";
import { parseDeployDeepLink, type DeploySearch } from "../lib/deployLink";
import { DEFAULT_MOUNT_PATH, defaultDiskName } from "../lib/disks";
import { requireAuth } from "../lib/guard";
import { isPinnedImageRef } from "../lib/serviceSpec";
import { useDetour } from "../lib/useDetour";
import { useLeaveGuard } from "../lib/useLeaveGuard";
import { useRealName } from "../lib/useRealName";
import { useSkuTitle } from "../lib/useSkuTitle";
import { useRememberedListSearch } from "../stores/listSearch";
import { marketValidateSearch } from "./_console.market";

export const Route = createFileRoute("/_console/market_/create/$skuId")({
  validateSearch: (search: Record<string, unknown>): Omit<DeploySearch, "sku_id"> => {
    const parsed = parseDeployDeepLink(search);
    delete parsed.sku_id;
    return parsed;
  },
  beforeLoad: requireAuth,
  component: CreatePage,
});

/** Row ids the "still missing" links scroll to. */
const ROW = { image: "row-image", ssh: "row-ssh" } as const;

const RECOMMENDED_FRAMEWORK_ORDER = ["PyTorch", "TensorFlow", "Paddle", "Miniconda", "DataScience"];

/** What a detour keeps of the form. */
interface CreateDraft {
  gpuCount: number;
  billingMode: BillingMode;
  periodCount: number;
  imageSource: ImageSource;
  platformImage: string[] | undefined;
  imageTouched: boolean;
  customImage: string;
  myImage: string | undefined;
  diskMode: DiskMode;
  newDiskName: string;
  newDiskGb: number | undefined;
  keyIds: number[];
  name: string;
}

/** platform = curated images; mine = uploaded archives (own and tenant-shared); custom = a registry reference. */
type ImageSource = "platform" | "mine" | "custom";

function CreatePage() {
  const { t } = useTranslation(["web", "shared"]);
  const { t: tErr } = useTranslation("errors");
  const fmt = useFormat();
  const { formatHourlyPrice } = fmt;
  const skuTitle = useSkuTitle();
  const { skuId } = Route.useParams();
  const {
    gpus: gpusFromLink,
    period: periodFromLink,
    market: marketFromLink,
    count: countFromLink,
    draft: fromDetour,
  } = Route.useSearch();
  const detour = useDetour<CreateDraft>(`web-create-${skuId}`, fromDetour === true);
  const { restored } = detour;
  const navigate = useNavigate();
  const { message } = App.useApp();

  const { data: skus, isLoading: skusLoading, isError: skusError, refetch: refetchSkus } = useSkus();
  const sku = (skus ?? []).find((s) => s.id === Number(skuId));

  const imagesQ = useImages(Number(skuId) || undefined);
  const { data: images } = imagesQ;
  const { data: disks } = useDisks();
  const walletQ = useWallet();
  const { data: wallet } = walletQ;
  const { data: policies } = usePolicies();
  const { missing: unverified } = useRealName();
  const discounts = usePeriodDiscounts();
  const spotPolicy = useSpotPolicy();

  const [untouched] = useState(() => ({
    gpuCount: gpusFromLink ?? 1,
    billingMode: periodFromLink ?? (marketFromLink === "spot" ? ("spot" as const) : ("on_demand" as const)),
    periodCount: countFromLink ?? 1,
    newDiskName: defaultDiskName(),
  }));
  const [gpuCount, setGpuCount] = useState(restored.gpuCount ?? untouched.gpuCount);
  const [billingMode, setBillingMode] = useState<BillingMode>(restored.billingMode ?? untouched.billingMode);
  const [periodCount, setPeriodCount] = useState(restored.periodCount ?? untouched.periodCount);
  const [imageSource, setImageSource] = useState<ImageSource>(restored.imageSource ?? "platform");
  const [platformImage, setPlatformImage] = useState(restored.platformImage);
  const [imageTouched, setImageTouched] = useState(restored.imageTouched ?? false);
  const [moreImages, setMoreImages] = useState(false);
  const [customImage, setCustomImage] = useState(restored.customImage ?? "");
  const [myImage, setMyImage] = useState(restored.myImage);
  const [diskMode, setDiskMode] = useState<DiskMode>(restored.diskMode ?? "none");
  const [newDiskName, setNewDiskName] = useState(restored.newDiskName ?? untouched.newDiskName);
  const [newDiskGb, setNewDiskGb] = useState(restored.newDiskGb);
  const [keyIds, setKeyIds] = useState(restored.keyIds ?? []);
  const [name, setName] = useState(restored.name ?? "");
  const [moreOpen, setMoreOpen] = useState(Boolean(restored.name));
  const [phase, setPhase] = useState<"disk" | "instance" | null>(null);
  const [diskCreatedButFailed, setDiskCreatedButFailed] = useState<DiskOut | null>(null);
  const [noCapacity, setNoCapacity] = useState(false);
  const [submitted, setSubmitted] = useState(false);
  const [formNonce] = useState(() => crypto.randomUUID());
  const [mountedAt] = useState(() => Date.now());

  const isCpu = sku?.tier === "cpu";
  const diskGbValue = newDiskGb ?? policies?.disk_min_gb ?? 100;

  const usableImages = useMemo(
    () => (images ?? []).filter((img) => (/^\d/.test(img.cuda_version) ? !isCpu : isCpu)),
    [images, isCpu],
  );
  const cascade = useMemo(() => {
    const tree: Record<string, Record<string, Record<string, Record<string, string>>>> = {};
    for (const img of usableImages) {
      const cudaLabel = /^\d/.test(img.cuda_version) ? `CUDA ${img.cuda_version}` : img.cuda_version;
      (((tree[img.framework] ??= {})[img.framework_version] ??= {})[img.python_version] ??= {})[cudaLabel] =
        img.image_ref;
    }
    return Object.entries(tree).map(([fw, versions]) => ({
      value: fw,
      label: fw,
      children: Object.entries(versions).map(([ver, pys]) => ({
        value: ver,
        label: ver,
        children: Object.entries(pys).map(([py, cudas]) => ({
          value: py,
          label: `Python ${py}`,
          children: Object.entries(cudas).map(([cuda, ref]) => ({ value: ref, label: cuda })),
        })),
      })),
    }));
  }, [usableImages]);
  /** Image tiles: the first entry per framework (the backend sorts by framework / version), at most 4. */
  const quickImages = useMemo(() => {
    const byFramework = new Map<string, (typeof usableImages)[number]>();
    for (const img of usableImages) if (!byFramework.has(img.framework)) byFramework.set(img.framework, img);
    return Array.from(byFramework.values())
      .sort((a, b) => {
        const ia = RECOMMENDED_FRAMEWORK_ORDER.indexOf(a.framework);
        const ib = RECOMMENDED_FRAMEWORK_ORDER.indexOf(b.framework);
        return (ia < 0 ? 99 : ia) - (ib < 0 ? 99 : ib);
      })
      .slice(0, 4);
  }, [usableImages]);
  const pathOf = (img: (typeof usableImages)[number]): string[] => [
    img.framework,
    img.framework_version,
    img.python_version,
    img.image_ref,
  ];
  const defaultImage = quickImages[0];
  const effectivePlatformImage = platformImage ?? (!imageTouched && defaultImage ? pathOf(defaultImage) : undefined);

  const formDirty =
    gpuCount !== untouched.gpuCount ||
    billingMode !== untouched.billingMode ||
    periodCount !== untouched.periodCount ||
    imageSource !== "platform" ||
    imageTouched ||
    customImage.trim() !== "" ||
    myImage != null ||
    diskMode !== "none" ||
    newDiskName !== untouched.newDiskName ||
    newDiskGb != null ||
    name.trim() !== "";

  const leave = useLeaveGuard(formDirty);

  const leaveFor = (to: "verify" | "topUp") => {
    leave.bypass();
    detour.leaveFor(to, {
      gpuCount,
      billingMode,
      periodCount,
      imageSource,
      platformImage,
      imageTouched,
      customImage,
      myImage,
      diskMode,
      newDiskName,
      newDiskGb,
      keyIds,
      name,
    });
  };

  const pageTitle = t("create.title");
  const errText = useApiErrorText();
  const create = useCreateInstance({
    silentError: true,
    onSuccess: (data) => {
      const inst = data as InstanceOut;
      message.success(t("create.creating", { name: inst.name }));
      detour.clear();
      leave.bypass();
      void navigate({ to: "/instances/$uuid", params: { uuid: inst.uuid }, search: { tab: "access" } });
    },
  });
  const createDisk = useCreateDisk();

  const gpus = isCpu ? 0 : gpuCount;
  const priceUnits = isCpu ? 1 : gpuCount;

  const diskPriceGbMonth = policies?.disk_price_gb_month;
  const creatingDisk = diskMode === "new" && !hasDataDisk(disks);
  const diskDaily =
    diskPriceGbMonth === undefined || !creatingDisk
      ? undefined
      : diskDailyEstimate(diskPriceGbMonth, diskGbValue, fmt.minorUnits === 0 ? 0 : 2);

  const periodBlocked = sku != null && !sku.period_enabled;
  const spotBlocked = (sku != null && !sku.spot_enabled) || spotPolicy == null;
  const mode: BillingMode =
    (periodBlocked && isBillingPeriod(billingMode)) || (spotBlocked && billingMode === "spot")
      ? "on_demand"
      : billingMode;
  const isSpot = mode === "spot";
  const period = isBillingPeriod(mode) ? mode : null;
  const basePrice = sku?.price_hourly ?? "0";
  const unitHourly = (isSpot ? spotPriceOf(basePrice, spotPolicy) : null) ?? basePrice;
  const hourlyTotal = mulPrice(unitHourly, priceUnits);
  const quote =
    period && sku
      ? periodQuoteOf(sku.price_hourly, { units: billingUnits(gpus), period, periodCount }, discounts)
      : undefined;
  const expiresAt = period ? new Date(mountedAt + PERIOD_HOURS[period] * periodCount * 3_600_000).toISOString() : null;

  const needAmount = period ? quote?.amount : hourlyTotal;
  const balanceReady = wallet != null && (!period || quote != null);
  const enough = balanceReady && needAmount != null && compareAmounts(wallet.balance, needAmount) >= 0;

  const imageRef =
    imageSource === "platform" ? effectivePlatformImage?.[3] : imageSource === "mine" ? myImage : customImage.trim();
  const customInvalid = imageSource === "custom" && customImage.trim() !== "" && !isPinnedImageRef(customImage.trim());

  const imageIssue = !imageRef
    ? t("create.issueImage")
    : !isPinnedImageRef(imageRef)
      ? t("create.issueImagePinned")
      : null;
  const sshIssue = keyIds.length === 0 ? t("create.issueSsh") : null;

  const issues: { key: string; label: string; anchor: string }[] = [];
  if (imageIssue) issues.push({ key: "image", label: imageIssue, anchor: ROW.image });
  if (sshIssue) issues.push({ key: "ssh", label: sshIssue, anchor: ROW.ssh });
  const canSubmit = issues.length === 0;

  const marketSearch = marketValidateSearch(useRememberedListSearch("/market"));
  const goMarket = () =>
    leave.confirmLeave(() => {
      leave.bypass();
      void navigate({ to: "/market", search: marketSearch });
    });
  const back = { label: t("market.title"), onClick: goMarket };

  const doCreate = async () => {
    if (!imageRef || !sku) return;
    const idempotencyKey = idemKeyOf("inst", [
      formNonce,
      sku.id,
      gpus,
      mode,
      period ? periodCount : null,
      imageRef,
      [...keyIds].sort((a, b) => a - b).join(","),
      name || null,
      creatingDisk ? 1 : 0,
      creatingDisk ? newDiskName.trim() : null,
      creatingDisk ? diskGbValue : null,
    ]);
    try {
      let createdDisk: DiskOut | null = diskCreatedButFailed;
      if (creatingDisk && !createdDisk) {
        setPhase("disk");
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
      setPhase("instance");
      try {
        await create.mutateAsync({
          body: {
            sku_id: sku.id,
            gpu_count: gpus,
            image_ref: imageRef,
            ssh_key_ids: keyIds,
            name: name || null,
            ...(period
              ? { market: "subscription" as const, period, period_count: periodCount }
              : isSpot
                ? { market: "spot" as const }
                : {}),
          },
          idempotencyKey,
        });
        setDiskCreatedButFailed(null);
        setNoCapacity(false);
      } catch (err) {
        if (isApiError(err) && err.code === "NO_CAPACITY") {
          setNoCapacity(true);
        } else {
          message.error(errText(err));
        }
        if (createdDisk) setDiskCreatedButFailed(createdDisk);
      }
    } finally {
      setPhase(null);
    }
  };

  const submitLabel = period ? t("create.payAndCreate") : t("create.submit");
  const pending = phase !== null || create.isPending;
  const gate = useConsentGate({
    spot: isSpot,
    spotPolicy,
    confirmLabel: t("consent.spotConfirmCreate"),
    loading: pending,
    onProceed: () => doCreate(),
  });

  if (skusError && !skus) {
    return (
      <PageContainer title={pageTitle} back={back}>
        <DataErrorAlert onRetry={() => void refetchSkus()} />
      </PageContainer>
    );
  }
  if (!skus) {
    return (
      <PageContainer title={pageTitle} back={back}>
        <Card>
          <Skeleton active paragraph={{ rows: 6 }} loading={skusLoading} />
        </Card>
      </PageContainer>
    );
  }
  if (!sku) {
    return (
      <PageContainer title={pageTitle} back={back}>
        <Alert
          type="warning"
          showIcon
          title={t("create.skuMissing")}
          action={
            <Link to="/market">
              <Button size="small">{t("instances.goMarket")}</Button>
            </Link>
          }
        />
      </PageContainer>
    );
  }

  const pickImageSource = (next: ImageSource) => {
    setImageSource(next);
    setImageTouched(true);
    if (next !== "platform") setPlatformImage(undefined);
    if (next !== "custom") setCustomImage("");
    if (next !== "mine") setMyImage(undefined);
  };
  const pickPlatformImage = (path: string[] | undefined) => {
    setImageTouched(true);
    setPlatformImage(path);
  };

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
        <FormRow label={t("create.specRow")}>
          <SpecLine
            sku={sku}
            cards={priceUnits}
            extra={
              <Button type="link" style={{ paddingInline: 0 }} onClick={goMarket}>
                {t("create.change")}
              </Button>
            }
          />
        </FormRow>
        {gpuCountOptions(sku).length > 1 && (
          <FormRow label={t("create.qtyRow")}>
            <GpuCountChips
              sku={sku}
              value={gpuCount}
              onChange={(n) => {
                setGpuCount(n);
                setNoCapacity(false);
              }}
            />
          </FormRow>
        )}
        <FormRow label={t("create.billingRow")}>
          <BillingModeChips
            value={mode}
            onChange={setBillingMode}
            periodEnabled={!periodBlocked}
            spotEnabled={sku.spot_enabled}
            count={periodCount}
            onCountChange={setPeriodCount}
          />
        </FormRow>
        <FormRow
          id={ROW.image}
          label={t("create.imageCard")}
          required
          error={submitted && !customInvalid ? imageIssue : null}
        >
          <Space orientation="vertical" size={space.md} style={{ width: "100%" }}>
            <ChipRow<ImageSource>
              hideLabel
              label={t("create.imageSource")}
              value={imageSource}
              onChange={pickImageSource}
              options={[
                { value: "platform", label: t("create.tabPlatform") },
                { value: "mine", label: t("create.tabMine") },
                { value: "custom", label: t("create.tabCustom") },
              ]}
            />
            {imageSource === "platform" &&
              (imagesQ.isError ? (
                <DataErrorAlert onRetry={() => void imagesQ.refetch()} />
              ) : (
                <>
                  <OptionTileGroup
                    label={t("create.tabPlatform")}
                    hideLabel
                    columns="auto"
                    size="sm"
                    value={effectivePlatformImage?.[3]}
                    onChange={(ref) => {
                      const img = quickImages.find((i) => i.image_ref === ref);
                      if (img) pickPlatformImage(pathOf(img));
                    }}
                    options={quickImages.map((img) => ({
                      value: img.image_ref,
                      title: `${img.framework} ${img.framework_version}`,
                      description: [
                        /^\d/.test(img.cuda_version) ? `CUDA ${img.cuda_version}` : img.cuda_version,
                        `Python ${img.python_version}`,
                      ].join(" · "),
                    }))}
                  />
                  <div>
                    <Button type="link" style={{ paddingInline: 0 }} onClick={() => setMoreImages((v) => !v)}>
                      {moreImages ? t("create.lessImages") : t("create.moreImages")}
                    </Button>
                  </div>
                  {moreImages && (
                    <Cascader
                      style={{ width: "100%", maxWidth: 640 }}
                      options={cascade}
                      value={effectivePlatformImage}
                      onChange={pickPlatformImage}
                      placeholder={t("create.cascadePlaceholder")}
                      aria-label={t("create.moreImages")}
                      showSearch
                    />
                  )}
                </>
              ))}
            {imageSource === "mine" && (
              <MyImagePicker value={myImage} onChange={setMyImage} purpose="dev" archs={sku.archs ?? []} />
            )}
            {imageSource === "custom" && (
              <>
                <Input
                  placeholder="registry.example.com/your/image:tag"
                  aria-label={t("create.tabCustom")}
                  value={customImage}
                  onChange={(e) => setCustomImage(e.target.value)}
                  status={customInvalid ? "error" : undefined}
                  className="mono"
                  style={{ maxWidth: 640 }}
                />
                {customInvalid ? (
                  <Typography.Text type="danger" style={{ fontSize: fontSize.caption }}>
                    {tErr("orchestrator.imageRefNotPinned")}
                  </Typography.Text>
                ) : (
                  <HelpLink topic="images" anchor="image-url">
                    {t("create.imageRequirements")}
                  </HelpLink>
                )}
              </>
            )}
          </Space>
        </FormRow>
        <FormRow label={t("create.diskRow")}>
          <DataDiskField mode={diskMode} onModeChange={setDiskMode} newGb={diskGbValue} onNewGbChange={setNewDiskGb} />
        </FormRow>
        <FormRow id={ROW.ssh} label={t("create.sshRow")} required error={submitted ? sshIssue : null}>
          <SshKeyPicker value={keyIds} onChange={setKeyIds} />
        </FormRow>
        <div>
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
              <FormRow label={t("create.nameLabel")}>
                <Input
                  placeholder={t("create.namePlaceholder")}
                  maxLength={64}
                  aria-label={t("create.nameLabel")}
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                  style={{ maxWidth: controlWidth.lg }}
                />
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
        title={t("create.diskCreatedReuse", { name: diskCreatedButFailed.name })}
        action={
          <Link to="/storage">
            <Button size="small">{t("create.goStorage")}</Button>
          </Link>
        }
      />
    ),
    noCapacity && (
      <Alert
        key="capacity"
        type="warning"
        showIcon
        title={t("copy.noCapacityGuide")}
        action={
          <Button size="small" onClick={goMarket}>
            {t("create.changeSpecCta")}
          </Button>
        }
      />
    ),
    issues.length > 0 && (
      <MissingList
        key="missing"
        items={issues.map((i) => ({ key: i.key, label: i.label, onClick: () => scrollToSection(i.anchor) }))}
      />
    ),
  ];

  const action = (block: boolean) => (
    <span onClickCapture={() => setSubmitted(true)} style={block ? { display: "block" } : undefined}>
      {walletQ.isError ? (
        <GatedButton type="primary" size="large" block={block} reason={t("create.walletQueryFailedRetry")}>
          {submitLabel}
        </GatedButton>
      ) : unverified ? (
        <Button type="primary" danger size="large" block={block} onClick={() => leaveFor("verify")}>
          {t("create.unverifiedGoVerify")}
        </Button>
      ) : !balanceReady ? (
        <Button type="primary" size="large" block={block} loading disabled>
          {submitLabel}
        </Button>
      ) : enough ? (
        <Button type="primary" size="large" block={block} disabled={!canSubmit} loading={pending} onClick={gate.submit}>
          {phase === "disk" ? t("create.phaseDisk") : phase === "instance" ? t("create.phaseInstance") : submitLabel}
        </Button>
      ) : (
        <Button type="primary" danger size="large" block={block} onClick={() => leaveFor("topUp")}>
          {t("create.notEnoughGoRecharge")}
        </Button>
      )}
    </span>
  );

  return (
    <PageContainer title={pageTitle} back={back}>
      <OrderLayout
        form={form}
        summary={
          <OrderSummary
            title={isCpu ? skuTitle(sku) : t("create.orderTitle", { spec: skuTitle(sku), n: gpuCount })}
            mode={t(period ? periodMap[period].labelKey : marketMap[isSpot ? "spot" : "on_demand"].labelKey)}
            price={
              period
                ? quote
                  ? fmt.formatPeriodPrice(quote.amount, period, periodCount)
                  : "—"
                : formatHourlyPrice(hourlyTotal)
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

/** Switch-type modal: the types the node can take, why the others are unavailable, and the empty-node precondition. */

import { CheckCircleFilled, CloseCircleFilled } from "@ant-design/icons";
import { App, Button, Modal, Space, theme } from "antd";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import { space, tierMap, useApiErrorText, type Tier } from "@superdl/ui";
import { Mono, OptionTileGroup } from "@superdl/ui/components";

import { type NodeRow, useSwitchNodeType } from "../../api";
import { HelpLink } from "../../components/HelpLink";
import { activeInstances } from "./-nodeFacts";

/** Why a type is unavailable to a node (backend code) → locale key. */
export const BLOCK_KEY = {
  current: "nodes.blocked.current",
  model_unknown: "nodes.blocked.modelUnknown",
  passthrough_unsupported: "nodes.blocked.passthroughUnsupported",
  no_gpu: "nodes.blocked.noGpu",
} as const;

export type BlockCode = keyof typeof BLOCK_KEY;

/** The types a node with cards can be: a CPU node has no other type. */
export type SwitchTier = Exclude<Tier, "cpu">;

export interface TypeChoice {
  tier: SwitchTier;
  blocked: BlockCode | null;
}

function isSwitchTier(value: string): value is SwitchTier {
  return value === "dedicated" || value === "shared";
}

type SwitchFacts = Pick<NodeRow, "type_options" | "active_instances">;

/** The types offered for the node, each with the reason it cannot be picked. */
export function typeChoices(node: Pick<NodeRow, "type_options">): TypeChoice[] {
  return (node.type_options ?? []).flatMap((o) =>
    isSwitchTier(o.tier) ? [{ tier: o.tier, blocked: o.blocked ?? null }] : [],
  );
}

/** The type preselected when the modal opens: the first one the node can take. */
export function defaultChoice(node: Pick<NodeRow, "type_options">): SwitchTier | undefined {
  return typeChoices(node).find((c) => c.blocked === null)?.tier;
}

/** The switch can be sent: the picked type is open to the node and the node holds no instances. */
export function canSubmitSwitch(node: SwitchFacts, tier: Tier | undefined): boolean {
  if (tier === undefined || activeInstances(node) > 0) return false;
  return typeChoices(node).some((c) => c.tier === tier && c.blocked === null);
}

export function SwitchTypeModal({
  node,
  onClose,
  onDone,
}: {
  /** undefined = closed */
  node: NodeRow | undefined;
  onClose: () => void;
  onDone: () => void;
}) {
  return node ? <SwitchTypeDialog key={node.name} node={node} onClose={onClose} onDone={onDone} /> : null;
}

function SwitchTypeDialog({ node, onClose, onDone }: { node: NodeRow; onClose: () => void; onDone: () => void }) {
  const { t } = useTranslation(["admin", "shared"]);
  const errText = useApiErrorText();
  const { message } = App.useApp();
  const { token } = theme.useToken();
  const [tier, setTier] = useState(() => defaultChoice(node));
  const switchType = useSwitchNodeType({
    mutation: {
      onSuccess: () => {
        message.success(t("nodes.switchStarted"));
        onDone();
        onClose();
      },
      onError: (e) => message.error(errText(e, t("common.actionFailed", { action: t("nodes.switchType") }))),
    },
  });
  const busy = activeInstances(node);

  return (
    <Modal
      title={t("nodes.switchType")}
      open
      onCancel={onClose}
      destroyOnHidden
      footer={
        <Space>
          <Button onClick={onClose}>{t("common.cancel", { ns: "shared" })}</Button>
          <Button
            type="primary"
            disabled={!canSubmitSwitch(node, tier)}
            loading={switchType.isPending}
            onClick={() => tier && switchType.mutate({ nodeName: node.name, data: { tier } })}
          >
            {t("nodes.switchSubmit")}
          </Button>
        </Space>
      }
    >
      <Space orientation="vertical" size={space.md} style={{ width: "100%" }}>
        <Mono>{node.name}</Mono>
        <OptionTileGroup
          label={t("nodes.colType")}
          hideLabel
          columns={2}
          size="sm"
          value={tier}
          onChange={setTier}
          options={typeChoices(node).map((c) => ({
            value: c.tier,
            title: t(tierMap[c.tier].labelKey),
            reason: c.blocked ? t(BLOCK_KEY[c.blocked]) : undefined,
          }))}
        />
        <Space size={space.xs}>
          {busy > 0 ? (
            <CloseCircleFilled aria-hidden style={{ color: token.colorError }} />
          ) : (
            <CheckCircleFilled aria-hidden style={{ color: token.colorSuccess }} />
          )}
          <span>{busy > 0 ? t("nodes.switchBusy", { count: busy }) : t("nodes.switchEmpty")}</span>
        </Space>
        <HelpLink topic="nodes.switch">{t("nodes.switchHelp")}</HelpLink>
      </Space>
    </Modal>
  );
}

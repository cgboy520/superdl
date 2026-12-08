/** Node actions (table row and drawer head): stop / resume selling at once, then a menu with switch type and remove; a node that runs the platform itself has no remove. */

import { Space, Tag } from "antd";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import { nodeStatusMap, space, useFormat } from "@superdl/ui";
import { Mono, RowMoreMenu, StatusTag } from "@superdl/ui/components";

import { isApiError, type NodeRow } from "../../api";
import { ActionButton } from "../../components/ActionButton";
import { activeInstances, isSwitching, offlineSince } from "./-nodeFacts";
import { typeChoices } from "./-SwitchTypeModal";

export interface NodeActionHandlers {
  /** on = stop selling, off = resume. */
  onCordon: (node: NodeRow, on: boolean) => Promise<void>;
  onSwitchType: (node: NodeRow) => void;
  onRemove: (node: NodeRow, force: boolean) => Promise<void>;
}

/** Node state: the status badge, how long an offline node has been gone, and a mark while its type is switching. */
export function NodeStatusCell({ node }: { node: NodeRow }) {
  const { t } = useTranslation();
  const { formatAgo } = useFormat();
  const since = offlineSince(node);
  return (
    <Space size={space.xs} wrap>
      <StatusTag
        map={nodeStatusMap}
        value={node.status}
        variant="text"
        icon
        extra={since ? ` · ${formatAgo(since)}` : undefined}
      />
      {isSwitching(node) && <Tag color="processing">{t("nodes.switching")}</Tag>}
    </Space>
  );
}

/** Remove with one confirmation; a node that still holds instances (known, or refused by the server) is removed by force on the next confirm. */
function RemoveNodeAction({
  node,
  gate,
  size,
  onRemove,
}: {
  node: NodeRow;
  gate: string | undefined;
  size: "small" | "middle";
  onRemove: NodeActionHandlers["onRemove"];
}) {
  const { t } = useTranslation();
  const [refused, setRefused] = useState(false);
  const force = refused || activeInstances(node) > 0;
  return (
    <ActionButton
      type="text"
      size={size}
      danger
      label={t("nodes.remove")}
      title={t("nodes.removeTitle")}
      mode="confirm"
      target={<Mono>{node.name}</Mono>}
      consequence={force ? t("nodes.removeForce") : t("nodes.removeConsequence")}
      disabledReason={gate}
      onSubmit={async () => {
        try {
          await onRemove(node, force);
        } catch (e) {
          if (isApiError(e) && e.message_key === "nodes.nodeHasInstances") setRefused(true);
          throw e;
        }
      }}
    />
  );
}

export function NodeActions({
  node,
  writable,
  size = "small",
  onCordon,
  onSwitchType,
  onRemove,
}: NodeActionHandlers & {
  node: NodeRow;
  writable: boolean;
  size?: "small" | "middle";
}) {
  const { t } = useTranslation();
  const stopped = node.status === "Cordoned";
  const gate = writable ? undefined : t("common.opsOnly");
  const action = stopped ? t("nodes.resume") : t("nodes.stop");
  return (
    <Space size={space.sm}>
      <ActionButton
        size={size}
        label={action}
        title={action}
        disabledReason={gate}
        onSubmit={() => onCordon(node, !stopped)}
      />
      <RowMoreMenu
        size={size}
        items={[
          {
            key: "switch",
            label: t("nodes.switchType"),
            reason: gate ?? (typeChoices(node).length === 0 ? t("nodes.switchNone") : undefined),
            onClick: () => onSwitchType(node),
          },
        ]}
      >
        {!node.infra && <RemoveNodeAction node={node} gate={gate} size={size} onRemove={onRemove} />}
      </RowMoreMenu>
    </Space>
  );
}

/** A failure worded by its cause; the text the machine reported opens on click. */

import { CopyField } from "@superdl/ui/components";
import { Popover, Typography } from "antd";

export function FailureCause({ label, raw }: { label: string; raw?: string | null }) {
  if (!raw) return <Typography.Text type="danger">{label}</Typography.Text>;
  return (
    <Popover
      trigger="click"
      placement="topLeft"
      content={
        <div style={{ maxWidth: 480 }}>
          <CopyField value={raw} code block />
        </div>
      }
    >
      <Typography.Text type="danger" style={{ cursor: "pointer" }} underline>
        {label}
      </Typography.Text>
    </Popover>
  );
}

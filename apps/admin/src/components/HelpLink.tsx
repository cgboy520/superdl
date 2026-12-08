/** "How to…" link: opens the quick-help panel on one topic. */

import { QuestionCircleOutlined } from "@ant-design/icons";
import { Button } from "antd";
import type { ReactNode } from "react";

import { openHelp } from "../lib/helpBus";

export function HelpLink({ topic, children }: { topic: string; children: ReactNode }) {
  return (
    <Button
      type="link"
      size="small"
      icon={<QuestionCircleOutlined />}
      style={{ paddingInline: 0 }}
      onClick={() => openHelp(topic)}
    >
      {children}
    </Button>
  );
}

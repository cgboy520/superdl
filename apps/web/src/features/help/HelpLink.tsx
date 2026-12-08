/** The one form of explanation allowed on an operation page: a link to a help-centre article. In the console it opens the article in a drawer; elsewhere it opens the public page in a new tab. */

import type { MouseEvent, ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { useStore } from "zustand";

import { helpDrawerStore } from "./drawerStore";
import { helpHref, type HelpTopic } from "./topics";

export function HelpLink({ topic, anchor, children }: { topic: HelpTopic; anchor?: string; children?: ReactNode }) {
  const { t } = useTranslation();
  const hosted = useStore(helpDrawerStore, (s) => s.hosts > 0);
  const onClick = (e: MouseEvent<HTMLAnchorElement>) => {
    if (!hosted || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
    e.preventDefault();
    helpDrawerStore.getState().open(topic, anchor);
  };
  return (
    <a href={helpHref(topic, anchor)} target="_blank" rel="noreferrer" onClick={onClick}>
      {children ?? t("help.learnMore")}
    </a>
  );
}

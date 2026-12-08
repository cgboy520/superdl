/** In-console help: the article a HelpLink points at, in a right-hand drawer over the current page. Mounted once in the console layout. */

import { drawerWidth, space } from "@superdl/ui";
import { DataErrorAlert } from "@superdl/ui/components";
import { Link } from "@tanstack/react-router";
import { Drawer, Skeleton } from "antd";
import { useEffect, useRef } from "react";
import { useTranslation } from "react-i18next";
import { useStore } from "zustand";

import { useHelpArticle } from "./articles";
import { helpDrawerStore } from "./drawerStore";
import { HelpArticleView } from "./HelpArticleView";
import { helpHref, type HelpTopic } from "./topics";

const ID_PREFIX = "help-drawer-";

function DrawerArticle({ topic, anchor }: { topic: HelpTopic; anchor: string | undefined }) {
  const { article, isError, refetch } = useHelpArticle(topic);
  const top = useRef<HTMLDivElement>(null);
  const ready = article !== undefined;
  useEffect(() => {
    if (!ready) return;
    const target = anchor ? document.getElementById(`${ID_PREFIX}${anchor}`) : null;
    (target ?? top.current)?.scrollIntoView();
  }, [ready, topic, anchor]);
  if (isError) return <DataErrorAlert onRetry={refetch} />;
  if (!article) return <Skeleton active paragraph={{ rows: 10 }} />;
  return (
    <>
      <div ref={top} />
      <HelpArticleView
        article={article}
        idPrefix={ID_PREFIX}
        target={{ onTopic: (to, toAnchor) => helpDrawerStore.getState().open(to, toAnchor) }}
      />
    </>
  );
}

export function HelpDrawer() {
  const { t } = useTranslation();
  const topic = useStore(helpDrawerStore, (s) => s.topic);
  const anchor = useStore(helpDrawerStore, (s) => s.anchor);
  useEffect(() => helpDrawerStore.getState().register(), []);
  const close = () => helpDrawerStore.getState().close();
  return (
    <Drawer
      open={topic !== null}
      onClose={close}
      size={drawerWidth.md}
      title={topic ? t(`help.topic.${topic}`) : null}
      destroyOnHidden
      footer={
        topic && (
          <div style={{ display: "flex", flexWrap: "wrap", justifyContent: "space-between", gap: space.md }}>
            <a href={helpHref(topic, anchor)} target="_blank" rel="noreferrer">
              {t("help.openInNewTab")}
            </a>
            <Link to="/support" onClick={close}>
              {t("help.stillStuck")}
            </Link>
          </div>
        )
      }
    >
      {topic && <DrawerArticle topic={topic} anchor={anchor} />}
    </Drawer>
  );
}

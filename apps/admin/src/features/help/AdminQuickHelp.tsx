/** Quick help of the admin console: the shared panel fed with the topics of the current page. Mounted once in the console layout; `openHelp` opens it from anywhere. */

import { QuickHelp } from "@superdl/ui/components";
import { useRouter, useRouterState } from "@tanstack/react-router";
import { useCallback, useEffect, useState } from "react";

import { HELP_OPEN_EVENT } from "../../lib/helpBus";
import { groupTitle, useHelpArticles } from "./articles";
import { HELP_PATH, helpHref, topicsForPath, type HelpGroup } from "./topics";

export function AdminQuickHelp() {
  const articles = useHelpArticles();
  const router = useRouter();
  const pathname = useRouterState({ select: (s) => s.location.pathname });
  const section = useRouterState({
    select: (s) => {
      const value = (s.location.search as Record<string, unknown>).s;
      return typeof value === "string" ? value : undefined;
    },
  });
  const [open, setOpen] = useState(false);
  const [current, setCurrent] = useState<string | null>(null);

  useEffect(() => {
    const onOpen = (e: Event) => {
      setCurrent((e as CustomEvent<string | undefined>).detail ?? null);
      setOpen(true);
    };
    window.addEventListener(HELP_OPEN_EVENT, onOpen);
    return () => window.removeEventListener(HELP_OPEN_EVENT, onOpen);
  }, []);

  const articleTitle = useCallback((group: HelpGroup) => groupTitle(articles, group), [articles]);

  if (pathname === HELP_PATH) {
    if (open) setOpen(false);
    return null;
  }
  return (
    <QuickHelp
      articles={articles}
      articleTitle={articleTitle}
      pageRefs={topicsForPath(pathname, section)}
      open={open}
      onOpenChange={(next) => {
        if (next) setCurrent(null);
        setOpen(next);
      }}
      current={current}
      onCurrentChange={setCurrent}
      allHelpHref={helpHref}
      onAllHelp={(ref) => {
        setOpen(false);
        router.history.push(helpHref(ref));
      }}
      onPage={(path) => router.history.push(path)}
    />
  );
}

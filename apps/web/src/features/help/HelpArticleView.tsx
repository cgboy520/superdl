/** One help article of the user console: the shared renderer with this console's topics, URLs and the live GPU table. */

import {
  HelpArticleView as SharedHelpArticleView,
  type HelpLinkScheme,
  type HelpLinkTarget,
} from "@superdl/ui/components";

import type { HelpArticle } from "./articles";
import { GPU_REFERENCE_SECTION, GpuReference } from "./GpuReference";
import { helpHref, isHelpTopic, type HelpTopic } from "./topics";

const SCHEME: HelpLinkScheme<HelpTopic> = { isTopic: isHelpTopic, href: helpHref };

export function HelpArticleView({
  article,
  target,
  idPrefix,
}: {
  article: HelpArticle;
  target: HelpLinkTarget<HelpTopic>;
  /** Prefix of the heading ids; the drawer sets one so its ids never collide with the page under it. */
  idPrefix?: string;
}) {
  return (
    <SharedHelpArticleView
      article={article}
      scheme={SCHEME}
      target={target}
      idPrefix={idPrefix}
      sectionExtra={(s) => article.topic === "gpu" && s.id === GPU_REFERENCE_SECTION && <GpuReference />}
    />
  );
}

/** One help article: its sections as headings with stable ids, bodies rendered from Markdown. */

import { fontSize, layout, space } from "@superdl/ui";
import { LegalMarkdown } from "@superdl/ui/components";
import { theme, Typography } from "antd";
import type { ComponentProps, MouseEvent, ReactNode } from "react";

import type { HelpArticle } from "./articles";
import { GPU_REFERENCE_SECTION, GpuReference } from "./GpuReference";
import { helpHref, isHelpTopic, type HelpTopic } from "./topics";

type Components = NonNullable<ComponentProps<typeof LegalMarkdown>["components"]>;

export interface HelpLinkTarget {
  /** Another article (or another section of this one). */
  onTopic: (topic: HelpTopic, anchor?: string) => void;
  /** A console page such as /billing; absent = open it in a new tab. */
  onPage?: (path: string) => void;
}

/** `topic.md#id`, the form articles use to link to each other. */
function parseArticleRef(href: string): { topic: HelpTopic; anchor?: string } | null {
  const m = /^([a-z]+)\.md(?:#([a-z0-9-]+))?$/.exec(href);
  if (!m) return null;
  const [, topic, anchor] = m;
  return topic && isHelpTopic(topic) ? { topic, anchor } : null;
}

function articleLink(article: HelpArticle, target: HelpLinkTarget) {
  return function ArticleLink({ href, children }: { href?: string; children?: ReactNode }) {
    const url = href ?? "";
    const plainClick = (e: MouseEvent) => e.button === 0 && !e.metaKey && !e.ctrlKey && !e.shiftKey && !e.altKey;
    if (url.startsWith("#")) {
      return (
        <a
          href={url}
          onClick={(e) => {
            if (!plainClick(e)) return;
            e.preventDefault();
            target.onTopic(article.topic, url.slice(1));
          }}
        >
          {children}
        </a>
      );
    }
    const help = parseArticleRef(url);
    if (help) {
      return (
        <a
          href={helpHref(help.topic, help.anchor)}
          onClick={(e) => {
            if (!plainClick(e)) return;
            e.preventDefault();
            target.onTopic(help.topic, help.anchor);
          }}
        >
          {children}
        </a>
      );
    }
    const onPage = target.onPage;
    if (url.startsWith("/") && onPage) {
      return (
        <a
          href={url}
          onClick={(e) => {
            if (!plainClick(e)) return;
            e.preventDefault();
            onPage(url);
          }}
        >
          {children}
        </a>
      );
    }
    return (
      <a href={url} target="_blank" rel="noreferrer">
        {children}
      </a>
    );
  };
}

export function HelpArticleView({
  article,
  target,
  idPrefix = "",
}: {
  article: HelpArticle;
  target: HelpLinkTarget;
  /** Prefix of the heading ids; the drawer sets one so its ids never collide with the page under it. */
  idPrefix?: string;
}) {
  const { token } = theme.useToken();
  const components: Components = { a: articleLink(article, target) };
  return (
    <div className="help-article">
      <style>{`
.help-article p, .help-article li { line-height: 1.8; color: ${token.colorText}; }
.help-article ul, .help-article ol { padding-inline-start: 1.4em; margin: 0 0 ${space.md}px; }
.help-article li > p { margin: 0; }
.help-article p a, .help-article li a { text-decoration: underline; text-underline-offset: 2px; }
.help-article pre { margin: ${space.sm}px 0 ${space.md}px; padding: ${space.md}px; border-radius: ${token.borderRadius}px; background: ${token.colorFillTertiary}; overflow-x: auto; font-size: ${fontSize.caption}px; line-height: 1.6; }
.help-article code { font-family: ${token.fontFamilyCode}; }
.help-article :not(pre) > code { padding: 1px 4px; border-radius: 4px; background: ${token.colorFillTertiary}; font-size: 0.92em; }
.help-article section + section { margin-top: ${space.xl}px; }
`}</style>
      {article.sections.map((s) => (
        <section key={s.id}>
          <Typography.Title
            level={3}
            id={`${idPrefix}${s.id}`}
            style={{ fontSize: token.fontSizeHeading4, scrollMarginTop: layout.scrollMarginTop }}
          >
            {s.title}
          </Typography.Title>
          <LegalMarkdown content={s.body} components={components} />
          {article.topic === "gpu" && s.id === GPU_REFERENCE_SECTION && <GpuReference />}
        </section>
      ))}
    </div>
  );
}

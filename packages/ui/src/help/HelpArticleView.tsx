/** Help article rendering: bodies from Markdown, section headings with stable ids, links between articles and to console pages handed to the host. */

import { theme, Typography } from "antd";
import type { ComponentProps, MouseEvent, ReactNode } from "react";

import { LegalMarkdown } from "../components/LegalMarkdown";
import { fontSize, layout, space } from "../tokens";
import type { HelpArticle, HelpSection } from "./articles";

type Components = NonNullable<ComponentProps<typeof LegalMarkdown>["components"]>;

export interface HelpLinkTarget<T extends string = string> {
  /** Another article (or another section of this one). */
  onTopic: (topic: T, anchor?: string) => void;
  /** A console page such as /billing; absent = open it in a new tab. */
  onPage?: (path: string) => void;
}

export interface HelpLinkScheme<T extends string = string> {
  /** Whether the file name of a `topic.md` link is an article of this help set. */
  isTopic: (value: string) => value is T;
  /** URL of an article or of one of its sections; the href of links to it. */
  href: (topic: T, anchor?: string) => string;
}

/** `topic.md#id`, the form articles use to link to each other. */
function parseArticleRef<T extends string>(
  href: string,
  scheme: HelpLinkScheme<T>,
): { topic: T; anchor?: string } | null {
  const m = /^([a-z]+)\.md(?:#([a-z0-9-]+))?$/.exec(href);
  if (!m) return null;
  const [, topic, anchor] = m;
  return topic && scheme.isTopic(topic) ? { topic, anchor } : null;
}

function articleLink<T extends string>(topic: T, scheme: HelpLinkScheme<T>, target: HelpLinkTarget<T>) {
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
            target.onTopic(topic, url.slice(1));
          }}
        >
          {children}
        </a>
      );
    }
    const help = parseArticleRef(url, scheme);
    if (help) {
      return (
        <a
          href={scheme.href(help.topic, help.anchor)}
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

function HelpStyles() {
  const { token } = theme.useToken();
  return (
    <style>{`
.help-article p, .help-article li { line-height: 1.8; color: ${token.colorText}; }
.help-article ul, .help-article ol { padding-inline-start: 1.4em; margin: 0 0 ${space.md}px; }
.help-article li > p { margin: 0; }
.help-article p a, .help-article li a { text-decoration: underline; text-underline-offset: 2px; }
.help-article pre { margin: ${space.sm}px 0 ${space.md}px; padding: ${space.md}px; border-radius: ${token.borderRadius}px; background: ${token.colorFillTertiary}; overflow-x: auto; font-size: ${fontSize.caption}px; line-height: 1.6; }
.help-article code { font-family: ${token.fontFamilyCode}; }
.help-article :not(pre) > code { padding: 1px 4px; border-radius: 4px; background: ${token.colorFillTertiary}; font-size: 0.92em; }
.help-article section + section { margin-top: ${space.xl}px; }
.help-article > :last-child, .help-article section > :last-child { margin-bottom: 0; }
`}</style>
  );
}

interface LinkProps<T extends string> {
  scheme: HelpLinkScheme<T>;
  target: HelpLinkTarget<T>;
}

/** The body of one section on its own, without a heading. */
export function HelpSectionBody<T extends string>({
  topic,
  section,
  scheme,
  target,
}: LinkProps<T> & { topic: T; section: HelpSection }) {
  const components: Components = { a: articleLink(topic, scheme, target) };
  return (
    <div className="help-article">
      <HelpStyles />
      <LegalMarkdown content={section.body} components={components} />
    </div>
  );
}

/** One article: every section under its heading. */
export function HelpArticleView<T extends string>({
  article,
  scheme,
  target,
  idPrefix = "",
  sectionExtra,
}: LinkProps<T> & {
  article: HelpArticle<T>;
  /** Prefix of the heading ids; a drawer sets one so its ids never collide with the page under it. */
  idPrefix?: string;
  /** Content the host appends to a section, such as a live table. */
  sectionExtra?: (section: HelpSection) => ReactNode;
}) {
  const { token } = theme.useToken();
  const components: Components = { a: articleLink(article.topic, scheme, target) };
  return (
    <div className="help-article">
      <HelpStyles />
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
          {sectionExtra?.(s)}
        </section>
      ))}
    </div>
  );
}

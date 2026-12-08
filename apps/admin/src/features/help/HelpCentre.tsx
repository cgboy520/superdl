/** Help centre: every help topic by group on the left, one topic on the right, search across all of them. The host owns the selected topic. */

import { SearchOutlined } from "@ant-design/icons";
import { controlWidth, findSection, fontSize, layout, searchHelp, sectionRef, space } from "@superdl/ui";
import { HelpSectionBody, PageContainer, type HelpLinkScheme, type HelpLinkTarget } from "@superdl/ui/components";
import { Button, Card, Grid, Input, Menu, Typography, type MenuProps } from "antd";
import { useEffect, useRef, useState, type CSSProperties } from "react";
import { useTranslation } from "react-i18next";

import { groupTitle, useHelpArticles, type AdminHelpArticle } from "./articles";
import { DEFAULT_TOPICS, helpHref, isHelpGroup, type HelpGroup } from "./topics";

const NAV_MIN_WIDTH = 220;
const NAV_MAX_WIDTH = 280;
const ARTICLE_MIN_WIDTH = 480;
const ARTICLE_MAX_WIDTH = 760;

/** Topic id of a link target: the named section, or the first one of the group. */
function topicIdOf(articles: AdminHelpArticle[], group: HelpGroup, anchor: string | undefined): string | undefined {
  const id = anchor ?? articles.find((a) => a.topic === group)?.sections[0]?.id;
  return id === undefined ? undefined : sectionRef(group, id);
}

export function HelpCentre({
  topic,
  onTopic,
  onPage,
}: {
  /** Topic id from the URL; unknown or absent = the first getting-started topic. */
  topic: string | undefined;
  onTopic: (topicId: string) => void;
  /** A console page link inside a topic. */
  onPage: (path: string) => void;
}) {
  const { t } = useTranslation("shared");
  const articles = useHelpArticles();
  const [query, setQuery] = useState("");
  const [openGroups, setOpenGroups] = useState<string[]>([]);

  const wide = Grid.useBreakpoint().lg ?? false;
  const articleBox = useRef<HTMLDivElement>(null);
  const shown = useRef<string | undefined>(undefined);

  const entry = findSection(articles, topic) ?? findSection(articles, DEFAULT_TOPICS[0]);
  const entryRef = entry?.ref;
  useEffect(() => {
    if (shown.current !== undefined && shown.current !== entryRef) {
      articleBox.current?.scrollIntoView({ block: "nearest" });
    }
    shown.current = entryRef;
  }, [entryRef]);
  const searching = query.trim() !== "";
  const title = (group: HelpGroup) => groupTitle(articles, group);

  const hits = searching ? searchHelp(articles, title, query) : [];
  const items: MenuProps["items"] = searching
    ? hits.map((hit) => ({
        key: sectionRef(hit.topic, hit.sectionId),
        label: (
          <span style={{ display: "flex", justifyContent: "space-between", gap: space.sm }}>
            <span style={{ overflow: "hidden", textOverflow: "ellipsis" }}>{hit.sectionTitle}</span>
            <Typography.Text type="secondary" style={{ flexShrink: 0, fontSize: fontSize.caption }}>
              {title(hit.topic)}
            </Typography.Text>
          </span>
        ),
      }))
    : articles.map((article) => ({
        key: article.topic,
        label: article.title ?? article.topic,
        children: article.sections.map((section) => ({
          key: sectionRef(article.topic, section.id),
          label: section.title,
        })),
      }));

  const scheme: HelpLinkScheme<HelpGroup> = {
    isTopic: isHelpGroup,
    href: (group, anchor) => helpHref(topicIdOf(articles, group, anchor)),
  };
  const target: HelpLinkTarget<HelpGroup> = {
    onTopic: (group, anchor) => {
      const id = topicIdOf(articles, group, anchor);
      if (id) onTopic(id);
    },
    onPage,
  };
  const related = entry ? entry.article.sections.filter((s) => s.id !== entry.section.id) : [];
  // beside a navigation longer than the screen the topic stays in view
  const pinned: CSSProperties = wide
    ? {
        position: "sticky",
        top: layout.scrollMarginTop,
        maxHeight: `calc(100vh - ${layout.scrollMarginTop + space.xl}px)`,
        overflowY: "auto",
      }
    : {};

  return (
    <PageContainer
      title={t("help.centre")}
      extra={
        <Input
          type="search"
          allowClear
          prefix={<SearchOutlined />}
          aria-label={t("help.search")}
          placeholder={t("help.search")}
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          style={{ width: controlWidth.md }}
        />
      }
    >
      <div style={{ display: "flex", flexWrap: "wrap", alignItems: "flex-start", gap: space.xl }}>
        <Card
          style={{ flex: `1 0 ${NAV_MIN_WIDTH}px`, maxWidth: NAV_MAX_WIDTH }}
          styles={{ body: { padding: space.sm } }}
        >
          <nav aria-label={t("help.contents")}>
            {searching && (
              <Typography.Text
                type="secondary"
                role="status"
                style={{ display: "block", padding: `${space.xs}px ${space.md}px`, fontSize: fontSize.caption }}
              >
                {hits.length > 0 ? t("help.results") : t("help.empty")}
              </Typography.Text>
            )}
            <Menu
              mode="inline"
              items={items}
              selectedKeys={entry ? [entry.ref] : []}
              openKeys={entry ? [...new Set([...openGroups, entry.article.topic])] : openGroups}
              onOpenChange={setOpenGroups}
              onClick={({ key }) => onTopic(key)}
              style={{ border: "none", background: "transparent" }}
            />
          </nav>
        </Card>
        {entry && (
          <Card
            ref={articleBox}
            style={{ flex: `999 1 ${ARTICLE_MIN_WIDTH}px`, minWidth: 0, maxWidth: ARTICLE_MAX_WIDTH, ...pinned }}
          >
            <article>
              <Typography.Text type="secondary" style={{ fontSize: fontSize.caption }}>
                {title(entry.article.topic)}
              </Typography.Text>
              <Typography.Title
                level={2}
                style={{ margin: `${space.xs}px 0 ${space.lg}px`, fontSize: fontSize.pageTitle }}
              >
                {entry.section.title}
              </Typography.Title>
              <HelpSectionBody topic={entry.article.topic} section={entry.section} scheme={scheme} target={target} />
            </article>
            {related.length > 0 && (
              <nav aria-label={t("help.related")} style={{ marginTop: space.xl }}>
                <Typography.Text type="secondary" style={{ display: "block", fontSize: fontSize.caption }}>
                  {t("help.related")}
                </Typography.Text>
                {related.map((section) => (
                  <Button
                    key={section.id}
                    type="link"
                    onClick={() => onTopic(sectionRef(entry.article.topic, section.id))}
                    style={{
                      display: "block",
                      height: "auto",
                      padding: "2px 0",
                      whiteSpace: "normal",
                      textAlign: "start",
                    }}
                  >
                    {section.title}
                  </Button>
                ))}
              </nav>
            )}
          </Card>
        )}
      </div>
    </PageContainer>
  );
}

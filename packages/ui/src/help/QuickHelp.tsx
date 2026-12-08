/** Quick help: a round button fixed at the bottom right opens a small panel that lists the help sections of the current page, searches every section and shows one section in place. The host owns the open state and the section being read. */

import { CloseOutlined, LeftOutlined, QuestionOutlined, RightOutlined, SearchOutlined } from "@ant-design/icons";
import { Button, Input, theme, Typography } from "antd";
import { useEffect, useMemo, useRef, useState, type CSSProperties, type MouseEvent } from "react";
import { useTranslation } from "react-i18next";

import { fontSize, space, zIndex } from "../tokens";
import { findSection, listSections, searchHelp, sectionRef, type HelpArticle } from "./articles";
import { HelpSectionBody, type HelpLinkScheme, type HelpLinkTarget } from "./HelpArticleView";

const PANEL_WIDTH = 360;
const PANEL_MAX_HEIGHT = 560;
const EDGE = 24;
/** Bottom offset: clear of a drawer or dialog footer. */
const BOTTOM = 72;
const BUTTON_SIZE = 48;

export interface QuickHelpProps<T extends string = string> {
  articles: HelpArticle<T>[];
  /** Name of an article, shown beside search hits and above the section being read. */
  articleTitle: (topic: T) => string;
  /** Section refs (`topic.section`) listed while the search box is empty, in display order. */
  pageRefs: readonly string[];
  open: boolean;
  onOpenChange: (open: boolean) => void;
  /** Ref of the section being read; null = the list. */
  current: string | null;
  onCurrentChange: (ref: string | null) => void;
  /** URL of the full help centre, on a section when one is given. */
  allHelpHref: (ref: string | null) => string;
  /** A plain click on the "all help" link; absent = the link navigates by its href. */
  onAllHelp?: (ref: string | null) => void;
  /** A console page link inside a section; absent = it opens in a new tab. */
  onPage?: (path: string) => void;
}

interface Row {
  ref: string;
  title: string;
  from?: string;
}

function isPlainClick(e: MouseEvent): boolean {
  return e.button === 0 && !e.metaKey && !e.ctrlKey && !e.shiftKey && !e.altKey;
}

export function QuickHelp<T extends string = string>({
  articles,
  articleTitle,
  pageRefs,
  open,
  onOpenChange,
  current,
  onCurrentChange,
  allHelpHref,
  onAllHelp,
  onPage,
}: QuickHelpProps<T>) {
  const { t } = useTranslation("shared");
  const { token } = theme.useToken();
  const [query, setQuery] = useState("");
  const panel = useRef<HTMLElement>(null);
  const toggle = useRef<HTMLButtonElement>(null);

  const reading = findSection(articles, current);
  const readingRef = reading?.ref ?? null;
  const searching = query.trim() !== "";

  const rows = useMemo<Row[]>(() => {
    if (searching) {
      return searchHelp(articles, articleTitle, query).map((hit) => ({
        ref: sectionRef(hit.topic, hit.sectionId),
        title: hit.sectionTitle,
        from: articleTitle(hit.topic),
      }));
    }
    const byRef = new Map(listSections(articles).map((entry) => [entry.ref, entry]));
    return pageRefs.flatMap((ref) => {
      const entry = byRef.get(ref);
      return entry ? [{ ref, title: entry.section.title }] : [];
    });
  }, [articles, articleTitle, pageRefs, query, searching]);

  useEffect(() => {
    if (open) panel.current?.focus({ preventScroll: true });
  }, [open, readingRef]);

  const close = () => {
    onOpenChange(false);
    toggle.current?.focus({ preventScroll: true });
  };

  const scheme: HelpLinkScheme<T> = {
    isTopic: (value): value is T => articles.some((a) => a.topic === value),
    href: (topic, anchor) => allHelpHref(refOf(articles, topic, anchor)),
  };
  const target: HelpLinkTarget<T> = {
    onTopic: (topic, anchor) => onCurrentChange(refOf(articles, topic, anchor)),
    onPage,
  };

  const footerLink: CSSProperties = {
    display: "block",
    padding: `${space.md}px ${space.lg}px`,
    borderTop: `1px solid ${token.colorBorderSecondary}`,
  };
  const allHelp = (
    <a
      href={allHelpHref(readingRef)}
      style={footerLink}
      onClick={(e) => {
        if (!onAllHelp || !isPlainClick(e)) return;
        e.preventDefault();
        onAllHelp(readingRef);
      }}
    >
      {reading ? t("help.openInCentre") : t("help.all")}
    </a>
  );

  return (
    <div
      style={{
        position: "fixed",
        insetInlineEnd: EDGE,
        insetBlockEnd: BOTTOM,
        zIndex: zIndex.quickHelp,
        display: "flex",
        flexDirection: "column",
        alignItems: "flex-end",
        gap: space.md,
        pointerEvents: "none",
      }}
    >
      {open && (
        <section
          ref={panel}
          role="dialog"
          aria-label={t("help.title")}
          tabIndex={-1}
          onKeyDown={(e) => {
            if (e.key !== "Escape") return;
            e.stopPropagation();
            close();
          }}
          style={{
            pointerEvents: "auto",
            width: PANEL_WIDTH,
            maxWidth: `calc(100vw - ${EDGE * 2}px)`,
            maxHeight: `min(${PANEL_MAX_HEIGHT}px, calc(100vh - ${BOTTOM + EDGE * 2 + BUTTON_SIZE}px))`,
            display: "flex",
            flexDirection: "column",
            overflow: "hidden",
            outline: "none",
            background: token.colorBgElevated,
            border: `1px solid ${token.colorBorderSecondary}`,
            borderRadius: token.borderRadiusLG,
            boxShadow: token.boxShadowSecondary,
            color: token.colorText,
          }}
        >
          <div
            style={{
              display: "flex",
              alignItems: "center",
              justifyContent: "space-between",
              padding: `${space.sm}px ${space.sm}px ${space.sm}px ${space.lg}px`,
              borderBottom: `1px solid ${token.colorBorderSecondary}`,
            }}
          >
            <span style={{ fontWeight: 600 }}>{t("help.title")}</span>
            <Button type="text" icon={<CloseOutlined />} aria-label={t("help.close")} onClick={close} />
          </div>
          {reading ? (
            <div key={reading.ref} style={{ padding: `${space.sm}px ${space.lg}px ${space.lg}px`, overflowY: "auto" }}>
              <Button
                type="link"
                icon={<LeftOutlined />}
                onClick={() => onCurrentChange(null)}
                style={{ paddingInline: 0 }}
              >
                {t("help.back")}
              </Button>
              <Typography.Text type="secondary" style={{ display: "block", fontSize: fontSize.caption }}>
                {articleTitle(reading.article.topic)}
              </Typography.Text>
              <Typography.Title
                level={2}
                style={{ margin: `${space.xs}px 0 ${space.md}px`, fontSize: fontSize.sectionTitle }}
              >
                {reading.section.title}
              </Typography.Title>
              <HelpSectionBody
                topic={reading.article.topic}
                section={reading.section}
                scheme={scheme}
                target={target}
              />
            </div>
          ) : (
            <>
              <div style={{ padding: `${space.md}px ${space.lg}px ${space.sm}px` }}>
                <Input
                  type="search"
                  allowClear
                  prefix={<SearchOutlined />}
                  aria-label={t("help.search")}
                  placeholder={t("help.search")}
                  value={query}
                  onChange={(e) => setQuery(e.target.value)}
                />
              </div>
              <div style={{ padding: `0 ${space.sm}px ${space.sm}px`, overflowY: "auto" }}>
                <Typography.Text
                  type="secondary"
                  role={searching ? "status" : undefined}
                  style={{ display: "block", padding: `${space.xs}px ${space.sm}px`, fontSize: fontSize.caption }}
                >
                  {searching ? t("help.results") : t("help.thisPage")}
                </Typography.Text>
                {rows.map((row) => (
                  <Button
                    key={row.ref}
                    type="text"
                    block
                    onClick={() => onCurrentChange(row.ref)}
                    style={{ height: "auto", minHeight: 40, padding: `6px ${space.sm}px`, whiteSpace: "normal" }}
                  >
                    <span
                      style={{
                        display: "flex",
                        width: "100%",
                        alignItems: "center",
                        justifyContent: "space-between",
                        gap: space.md,
                        textAlign: "start",
                      }}
                    >
                      <span>{row.title}</span>
                      <span
                        style={{
                          display: "inline-flex",
                          alignItems: "center",
                          gap: space.xs,
                          flexShrink: 0,
                          fontSize: fontSize.caption,
                          color: token.colorTextSecondary,
                        }}
                      >
                        {row.from}
                        <RightOutlined aria-hidden />
                      </span>
                    </span>
                  </Button>
                ))}
                {rows.length === 0 && (
                  <Typography.Text type="secondary" style={{ display: "block", padding: space.sm }}>
                    {searching ? t("help.empty") : t("help.pageEmpty")}
                  </Typography.Text>
                )}
              </div>
            </>
          )}
          {allHelp}
        </section>
      )}
      <Button
        ref={toggle}
        type="primary"
        shape="circle"
        icon={<QuestionOutlined />}
        aria-label={t("help.title")}
        aria-expanded={open}
        onClick={() => onOpenChange(!open)}
        style={{
          pointerEvents: "auto",
          width: BUTTON_SIZE,
          height: BUTTON_SIZE,
          fontSize: 20,
          boxShadow: token.boxShadowSecondary,
        }}
      />
    </div>
  );
}

/** Ref of a link target: the named section, or the article's first one. */
function refOf<T extends string>(articles: HelpArticle<T>[], topic: T, anchor: string | undefined): string | null {
  const article = articles.find((a) => a.topic === topic);
  const id = anchor ?? article?.sections[0]?.id;
  return id === undefined ? null : sectionRef(topic, id);
}

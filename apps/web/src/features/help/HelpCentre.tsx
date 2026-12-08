/** Public help centre: topic navigation, one article at a time, search across every article of the current language. */

import { SearchOutlined } from "@ant-design/icons";
import { fontSize, layout, searchHelp, space } from "@superdl/ui";
import { DataErrorAlert, EmptyState } from "@superdl/ui/components";
import { Link, useNavigate, useRouter, useRouterState } from "@tanstack/react-router";
import { Button, Grid, Input, Skeleton, theme, Typography } from "antd";
import { useEffect, useState, type CSSProperties } from "react";
import { useTranslation } from "react-i18next";

import { AppTopBar } from "../../components/layout/AppTopBar";
import { SiteFooter } from "../../components/layout/SiteFooter";
import { useIsLoggedIn } from "../../stores/auth";
import { useHelpArticle, useHelpIndex } from "./articles";
import { HelpArticleView } from "./HelpArticleView";
import { SupportContact } from "./SupportContact";
import { HELP_TOPICS, type HelpTopic } from "./topics";

const PAGE_MAX_WIDTH = 1040;
const NAV_WIDTH = 200;
const ARTICLE_MAX_WIDTH = 720;
const SEARCH_MAX_WIDTH = 420;

function TopicNav({ current, wide, onPick }: { current: HelpTopic | null; wide: boolean; onPick: () => void }) {
  const { t } = useTranslation();
  const { token } = theme.useToken();
  return (
    <nav
      aria-label={t("help.categoryNav")}
      style={
        wide
          ? {
              flex: `0 0 ${NAV_WIDTH}px`,
              display: "flex",
              flexDirection: "column",
              gap: 2,
              position: "sticky",
              top: layout.scrollMarginTop,
            }
          : { display: "flex", flexWrap: "wrap", gap: space.sm, width: "100%" }
      }
    >
      {HELP_TOPICS.map((topic) => {
        const active = topic === current;
        return (
          <Link
            key={topic}
            to="/help/$topic"
            params={{ topic }}
            aria-current={active ? "page" : undefined}
            onClick={onPick}
            style={{
              padding: wide ? `10px ${space.md}px` : `6px ${space.md}px`,
              borderRadius: token.borderRadius,
              border: wide ? undefined : `1px solid ${active ? token.colorPrimary : token.colorBorder}`,
              background: active ? token.colorPrimaryBg : undefined,
              color: token.colorText,
              fontWeight: active ? 600 : 400,
              textDecoration: "none",
            }}
          >
            {t(`help.topic.${topic}`)}
          </Link>
        );
      })}
    </nav>
  );
}

function SearchResults({ query, onClear }: { query: string; onClear: () => void }) {
  const { t } = useTranslation();
  const index = useHelpIndex(true);
  if (index.isError) return <DataErrorAlert onRetry={index.refetch} />;
  if (!index.articles) return <Skeleton active paragraph={{ rows: 6 }} />;
  const hits = searchHelp(index.articles, (topic) => t(`help.topic.${topic}`), query);
  if (hits.length === 0) {
    return (
      <EmptyState
        scene="search"
        description={t("help.searchEmpty")}
        action={<Button onClick={onClear}>{t("help.clearSearch")}</Button>}
      />
    );
  }
  return (
    <div>
      <Typography.Paragraph type="secondary" role="status">
        {t("help.searchCount", { count: hits.length })}
      </Typography.Paragraph>
      <ul style={{ listStyle: "none", padding: 0, margin: 0, display: "flex", flexDirection: "column", gap: space.xl }}>
        {hits.map((hit) => (
          <li key={`${hit.topic}#${hit.sectionId}`}>
            <Link
              to="/help/$topic"
              params={{ topic: hit.topic }}
              hash={hit.sectionId}
              onClick={onClear}
              style={{ fontSize: fontSize.sectionTitle, fontWeight: 600 }}
            >
              {t(`help.topic.${hit.topic}`)} › {hit.sectionTitle}
            </Link>
            <Typography.Paragraph type="secondary" style={{ margin: `${space.xs}px 0 0` }}>
              {hit.snippet}
            </Typography.Paragraph>
          </li>
        ))}
      </ul>
    </div>
  );
}

function Article({ topic }: { topic: HelpTopic }) {
  const { t } = useTranslation();
  const { token } = theme.useToken();
  const navigate = useNavigate();
  const router = useRouter();
  const hash = useRouterState({ select: (s) => s.location.hash });
  const { article, isError, refetch } = useHelpArticle(topic);
  const ready = article !== undefined;
  useEffect(() => {
    if (!ready) return;
    const target = hash ? document.getElementById(hash) : null;
    if (target) target.scrollIntoView();
    else window.scrollTo({ top: 0 });
  }, [ready, topic, hash]);
  return (
    <>
      <Typography.Title level={2} style={{ marginTop: 0, fontSize: token.fontSizeHeading3 }}>
        {t(`help.topic.${topic}`)}
      </Typography.Title>
      {isError ? (
        <DataErrorAlert onRetry={refetch} />
      ) : article ? (
        <HelpArticleView
          article={article}
          target={{
            onTopic: (to, anchor) => void navigate({ to: "/help/$topic", params: { topic: to }, hash: anchor }),
            onPage: (path) => router.history.push(path),
          }}
        />
      ) : (
        <Skeleton active paragraph={{ rows: 10 }} />
      )}
    </>
  );
}

export function HelpCentre({ topic }: { topic: HelpTopic }) {
  const { t } = useTranslation();
  const { token } = theme.useToken();
  const screens = Grid.useBreakpoint();
  const wide = screens.md ?? false;
  const loggedIn = useIsLoggedIn();
  const [query, setQuery] = useState("");
  const searching = query.trim() !== "";
  const clear = () => setQuery("");
  const ticketLink: CSSProperties = {
    display: "inline-flex",
    alignItems: "center",
    height: token.controlHeightLG,
    padding: `0 ${space.lg}px`,
    border: `1px solid ${token.colorBorder}`,
    borderRadius: token.borderRadius,
    color: token.colorText,
    fontWeight: 500,
    textDecoration: "none",
  };

  return (
    <div style={{ minHeight: "100vh", display: "flex", flexDirection: "column" }}>
      <AppTopBar variant="public" />
      <div style={{ background: token.colorFillQuaternary, padding: `${space.xxl}px ${layout.contentPadding}px` }}>
        <div
          style={{
            maxWidth: PAGE_MAX_WIDTH,
            margin: "0 auto",
            display: "flex",
            flexWrap: "wrap",
            alignItems: "center",
            justifyContent: "space-between",
            gap: space.lg,
          }}
        >
          <Typography.Title level={1} style={{ margin: 0, fontSize: fontSize.kpi }}>
            {t("help.title")}
          </Typography.Title>
          <Input
            size="large"
            type="search"
            allowClear
            prefix={<SearchOutlined />}
            aria-label={t("help.searchLabel")}
            placeholder={t("help.searchPlaceholder")}
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            style={{ flex: "1 1 280px", maxWidth: SEARCH_MAX_WIDTH }}
          />
        </div>
      </div>
      <main
        id="main"
        style={{ flex: 1, padding: `${space.xl}px ${layout.contentPadding}px ${layout.sectionPaddingY}px` }}
      >
        <div
          style={{
            maxWidth: PAGE_MAX_WIDTH,
            margin: "0 auto",
            display: "flex",
            flexWrap: wide ? "nowrap" : "wrap",
            alignItems: "flex-start",
            gap: wide ? layout.sectionPaddingY : space.xl,
          }}
        >
          <TopicNav current={searching ? null : topic} wide={wide} onPick={clear} />
          <div style={{ flex: 1, minWidth: 0, maxWidth: ARTICLE_MAX_WIDTH }}>
            {searching ? <SearchResults query={query} onClear={clear} /> : <Article topic={topic} />}
            <div
              style={{
                marginTop: space.xxl,
                paddingTop: space.xl,
                borderTop: `1px solid ${token.colorBorderSecondary}`,
                display: "flex",
                flexWrap: "wrap",
                alignItems: "center",
                gap: `${space.md}px ${space.xl}px`,
              }}
            >
              {loggedIn ? (
                <Link to="/support" style={ticketLink}>
                  {t("help.stillStuck")}
                </Link>
              ) : (
                <Link to="/login" search={{ redirect: "/support" }} style={ticketLink}>
                  {t("help.stillStuck")}
                </Link>
              )}
              <SupportContact />
            </div>
          </div>
        </div>
      </main>
      <SiteFooter />
    </div>
  );
}

/** Help articles: Markdown split into sections by `## Title {#id}` lines, an optional first line `# Title` names the article. `{{token}}` stands for a value the host fills in; links are `topic.md#id` (another article), `#id` (same article) and `{{console}}/path` (a console page). */

export interface HelpSection {
  id: string;
  title: string;
  body: string;
}

export interface HelpArticle<T extends string = string> {
  /** File name of the article without the extension. */
  topic: T;
  /** The `# Title` line; absent when the host names its articles in its own catalogue. */
  title?: string;
  sections: HelpSection[];
}

const TITLE_RE = /^# (.+?)\s*$/;
const SECTION_RE = /^## (.+?) \{#([a-z0-9-]+)\}\s*$/;
/** Base path of the console in article links; the console and its help share one origin. */
const CONSOLE_TOKEN = "{{console}}";
const TOKEN_RE = /\{\{(\w+)\}\}/g;

export function parseArticle<T extends string>(topic: T, markdown: string): HelpArticle<T> {
  const sections: HelpSection[] = [];
  let title: string | undefined;
  let lines: string[] = [];
  const close = () => {
    const last = sections[sections.length - 1];
    if (last) last.body = lines.join("\n").trim();
    lines = [];
  };
  for (const line of markdown.replaceAll(CONSOLE_TOKEN, "").split("\n")) {
    const heading = SECTION_RE.exec(line);
    if (heading) {
      close();
      sections.push({ title: heading[1] ?? "", id: heading[2] ?? "", body: "" });
    } else if (sections.length === 0 && title === undefined && TITLE_RE.test(line)) {
      title = TITLE_RE.exec(line)?.[1];
    } else {
      lines.push(line);
    }
  }
  close();
  return title === undefined ? { topic, sections } : { topic, title, sections };
}

export type TokenValues = Partial<Record<string, number | string>>;

export function usesTokens(article: HelpArticle): boolean {
  return article.sections.some((s) => s.body.search(TOKEN_RE) >= 0);
}

/** Token → value; a token without a value becomes `fallback`. */
export function fillTokens(text: string, values: TokenValues, fallback = "—"): string {
  return text.replace(TOKEN_RE, (_, name: string) => {
    const value = values[name];
    return value === undefined ? fallback : String(value);
  });
}

export function fillArticle<T extends string>(article: HelpArticle<T>, values: TokenValues): HelpArticle<T> {
  return { ...article, sections: article.sections.map((s) => ({ ...s, body: fillTokens(s.body, values) })) };
}

/** Markdown source reduced to the text a reader sees, for search and snippets. */
export function plainText(markdown: string): string {
  return markdown
    .replace(/```/g, "")
    .replace(/\[([^\]]+)\]\([^)]*\)/g, "$1")
    .replace(/[*`]/g, "")
    .replace(/^\s*(?:-|\d+\.)\s+/gm, "")
    .replace(/\s+/g, " ")
    .trim();
}

export interface HelpHit<T extends string = string> {
  topic: T;
  sectionId: string;
  sectionTitle: string;
  snippet: string;
}

const SNIPPET_BEFORE = 24;
const SNIPPET_LENGTH = 96;

/** Sections whose title or text contains the query; a matching topic title brings all of its sections. */
export function searchHelp<T extends string>(
  articles: HelpArticle<T>[],
  topicTitle: (topic: T) => string,
  query: string,
): HelpHit<T>[] {
  const needle = query.trim().toLowerCase();
  if (needle === "") return [];
  const hits: HelpHit<T>[] = [];
  for (const article of articles) {
    const topicMatches = topicTitle(article.topic).toLowerCase().includes(needle);
    for (const section of article.sections) {
      const text = plainText(section.body);
      const at = text.toLowerCase().indexOf(needle);
      if (!topicMatches && at < 0 && !section.title.toLowerCase().includes(needle)) continue;
      const start = at > SNIPPET_BEFORE ? at - SNIPPET_BEFORE : 0;
      const end = start + SNIPPET_LENGTH;
      hits.push({
        topic: article.topic,
        sectionId: section.id,
        sectionTitle: section.title,
        snippet: `${start > 0 ? "…" : ""}${text.slice(start, end)}${end < text.length ? "…" : ""}`,
      });
    }
  }
  return hits;
}

/** `topic.section`: the id of one section across a set of articles. */
export function sectionRef(topic: string, sectionId: string): string {
  return `${topic}.${sectionId}`;
}

export interface HelpSectionEntry<T extends string = string> {
  ref: string;
  article: HelpArticle<T>;
  section: HelpSection;
}

/** Every section of the articles in order, keyed by its ref. */
export function listSections<T extends string>(articles: HelpArticle<T>[]): HelpSectionEntry<T>[] {
  return articles.flatMap((article) =>
    article.sections.map((section) => ({ ref: sectionRef(article.topic, section.id), article, section })),
  );
}

export function findSection<T extends string>(
  articles: HelpArticle<T>[],
  ref: string | null | undefined,
): HelpSectionEntry<T> | undefined {
  if (!ref) return undefined;
  return listSections(articles).find((entry) => entry.ref === ref);
}

/** Help-centre topics in page order; the id is the article file name and the URL segment. */
export const HELP_TOPICS = [
  "start",
  "connect",
  "gpu",
  "billing",
  "data",
  "images",
  "services",
  "network",
  "org",
  "account",
  "trouble",
] as const;

export type HelpTopic = (typeof HELP_TOPICS)[number];

export function isHelpTopic(value: string): value is HelpTopic {
  return (HELP_TOPICS as readonly string[]).includes(value);
}

/** Article URL; `anchor` is a heading id inside the article. */
export function helpHref(topic: HelpTopic, anchor?: string): string {
  return `/help/${topic}${anchor ? `#${anchor}` : ""}`;
}

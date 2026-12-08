/** Markdown rendering for legal documents and help articles: react-markdown + rehype-sanitize (default schema without img); one pipeline for both consoles. */

import ReactMarkdown, { type Components } from "react-markdown";
import rehypeSanitize, { defaultSchema } from "rehype-sanitize";

const schema = {
  ...defaultSchema,
  tagNames: (defaultSchema.tagNames ?? []).filter((tag) => tag !== "img"),
};

export function LegalMarkdown({ content, components }: { content: string; components?: Components }) {
  return (
    <ReactMarkdown rehypePlugins={[[rehypeSanitize, schema]]} components={components}>
      {content}
    </ReactMarkdown>
  );
}

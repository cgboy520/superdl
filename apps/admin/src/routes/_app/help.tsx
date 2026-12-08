/** Help centre: every admin help topic by group, with search; `?topic=` selects one. Read: every role. */

import { createFileRoute, useRouter } from "@tanstack/react-router";

import { HelpCentre } from "../../features/help/HelpCentre";

export const Route = createFileRoute("/_app/help")({
  validateSearch: (search: Record<string, unknown>): { topic?: string } => ({
    topic: typeof search.topic === "string" && search.topic !== "" ? search.topic : undefined,
  }),
  component: HelpPage,
});

function HelpPage() {
  const { topic } = Route.useSearch();
  const navigate = Route.useNavigate();
  const router = useRouter();
  return (
    <HelpCentre
      topic={topic}
      onTopic={(topicId) => void navigate({ search: { topic: topicId } })}
      onPage={(path) => router.history.push(path)}
    />
  );
}

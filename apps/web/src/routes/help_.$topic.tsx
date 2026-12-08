/** One help topic: /help/<topic>#<heading id>; an unknown topic goes back to /help. */

import { createFileRoute, redirect } from "@tanstack/react-router";

import { HelpCentre } from "../features/help/HelpCentre";
import { HELP_TOPICS, isHelpTopic } from "../features/help/topics";

export const Route = createFileRoute("/help_/$topic")({
  beforeLoad: ({ params }) => {
    if (!isHelpTopic(params.topic)) throw redirect({ to: "/help" });
  },
  component: HelpTopicPage,
});

function HelpTopicPage() {
  const { topic } = Route.useParams();
  return <HelpCentre topic={isHelpTopic(topic) ? topic : HELP_TOPICS[0]} />;
}

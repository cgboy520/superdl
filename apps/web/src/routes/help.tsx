/** Help centre entry: /help shows the first topic. */

import { createFileRoute } from "@tanstack/react-router";

import { HelpCentre } from "../features/help/HelpCentre";
import { HELP_TOPICS } from "../features/help/topics";

export const Route = createFileRoute("/help")({
  component: HelpHome,
});

function HelpHome() {
  return <HelpCentre topic={HELP_TOPICS[0]} />;
}

/** Opens the quick-help panel from anywhere in the console. */

export const HELP_OPEN_EVENT = "superdl:admin-help-open";

/** topic = a help topic id; omitted = the topics of the current page. */
export function openHelp(topic?: string): void {
  window.dispatchEvent(new CustomEvent<string | undefined>(HELP_OPEN_EVENT, { detail: topic }));
}

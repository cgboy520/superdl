import { useLocation } from "@tanstack/react-router";

/** Address of the current page, for a detour to lead back to. */
export function useHere(): string {
  return useLocation({ select: (l) => l.href });
}

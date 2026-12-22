/** Leaving an order form to verify or top up and coming back to it as it was: the form is saved to
 *  sessionStorage and the return address asks for it. Never put anything secret in the draft. */

import { useFormDraft } from "@superdl/ui";
import { useNavigate } from "@tanstack/react-router";
import { useState } from "react";

import { withDraft } from "./returnTo";
import { useHere } from "./useHere";

export function useDetour<T extends object>(key: string, restore: boolean) {
  const draft = useFormDraft<T>(key);
  const navigate = useNavigate();
  const here = useHere();
  const [restored] = useState<Partial<T>>(() => (restore ? draft.load() : undefined) ?? {});
  return {
    /** What the form starts from after a detour; empty otherwise */
    restored,
    clear: draft.clear,
    leaveFor: (to: "verify" | "topUp", values: T) => {
      draft.save(values);
      const next = withDraft(here);
      if (to === "verify") void navigate({ to: "/settings", search: { tab: "realname", next } });
      else void navigate({ to: "/billing", search: { next } });
    },
  };
}

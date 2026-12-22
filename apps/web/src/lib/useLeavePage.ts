import { useCallback, useEffect, useState } from "react";

/** Full-page hand-off to another address. `leaving` keeps the button busy until the page is gone
 *  and is released when the browser's Back restores this page from its cache. */
export function useLeavePage(): { leaving: boolean; leave: (url: string) => void } {
  const [leaving, setLeaving] = useState(false);
  useEffect(() => {
    const restored = (e: PageTransitionEvent) => {
      if (e.persisted) setLeaving(false);
    };
    window.addEventListener("pageshow", restored);
    return () => window.removeEventListener("pageshow", restored);
  }, []);
  const leave = useCallback((url: string) => {
    setLeaving(true);
    window.location.assign(url);
  }, []);
  return { leaving, leave };
}

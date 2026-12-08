import { space } from "@superdl/ui";
import type { ReactNode } from "react";

/** Field label with a link at the right end (the link stays outside the <label>). */
export function LabelRow({ htmlFor, label, extra }: { htmlFor: string; label: string; extra?: ReactNode }) {
  return (
    <div
      style={{
        display: "flex",
        justifyContent: "space-between",
        alignItems: "center",
        marginBottom: space.sm,
        gap: space.sm,
      }}
    >
      <label htmlFor={htmlFor}>{label}</label>
      {extra}
    </div>
  );
}

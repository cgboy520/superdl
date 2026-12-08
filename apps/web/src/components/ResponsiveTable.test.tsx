/** Narrow-screen rendering of a table: one card per row built from the table's own columns. */
import { render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { RowCards } from "./ResponsiveTable";

interface Row {
  id: number;
  name: string;
  remark: string | null;
}

const COLUMNS = [
  { title: "Name", dataIndex: "name" },
  { title: "Remark", render: (_: unknown, r: Row) => r.remark },
  { title: "Actions", key: "actions", render: (_: unknown, r: Row) => <button type="button">Delete {r.name}</button> },
];

describe("RowCards", () => {
  it("shows every row as a card: title, labelled values and the row action; a phone user would otherwise lose columns", () => {
    render(
      <RowCards<Row>
        rows={[
          { id: 1, name: "alpha", remark: "first" },
          { id: 2, name: "beta", remark: null },
        ]}
        columns={COLUMNS}
        rowKey={(r) => r.id}
      />,
    );
    const cards = screen.getAllByRole("listitem");
    expect(cards).toHaveLength(2);
    const [first, second] = cards as [HTMLElement, HTMLElement];
    expect(within(first).getByText("alpha")).toBeTruthy();
    expect(within(first).getByText("Remark")).toBeTruthy();
    expect(within(first).getByText("first")).toBeTruthy();
    expect(within(first).getByRole("button", { name: "Delete alpha" })).toBeTruthy();
    // An empty value drops its label instead of leaving a dangling one.
    expect(within(second).queryByText("Remark")).toBeNull();
  });

  it("shows the empty block when there are no rows", () => {
    render(<RowCards<Row> rows={[]} columns={COLUMNS} rowKey={(r) => r.id} empty="Nothing yet" />);
    expect(screen.getByText("Nothing yet")).toBeTruthy();
    expect(screen.queryByRole("listitem")).toBeNull();
  });
});

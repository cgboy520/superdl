/** Table on wide screens, one card per row below md. The card is built from the same columns: the first is the title, a column keyed "actions" the footer, the rest label / value lines (empty and "—" values are skipped). */

import { fontWeight, layout, space } from "@superdl/ui";
import { type CursorListQuery, LoadMore, TableErrorEmpty } from "@superdl/ui/components";
import { Grid, Skeleton, Table, theme, Typography } from "antd";
import type { TableProps } from "antd";
import type { ColumnType } from "antd/es/table";
import type { Key, ReactNode } from "react";

function cellOf<T>(col: ColumnType<T>, row: T, index: number): ReactNode {
  const raw = typeof col.dataIndex === "string" ? (row as Record<string, unknown>)[col.dataIndex] : undefined;
  return col.render ? (col.render(raw, row, index) as ReactNode) : (raw as ReactNode);
}

function isBlank(node: ReactNode): boolean {
  return node == null || node === "" || node === false || node === "—";
}

export function RowCards<T>({
  rows,
  columns,
  rowKey,
  loading,
  empty,
}: {
  rows: readonly T[];
  columns: readonly ColumnType<T>[];
  rowKey: (row: T, index: number) => Key;
  loading?: boolean;
  empty?: ReactNode;
}) {
  const { token } = theme.useToken();
  if (loading) return <Skeleton active title={{ width: "40%" }} paragraph={{ rows: 2 }} />;
  if (rows.length === 0) return <div style={{ padding: `${space.lg}px 0`, textAlign: "center" }}>{empty}</div>;
  const [head, ...rest] = columns;
  const actions = rest.find((c) => c.key === "actions");
  const fields = rest.filter((c) => c !== actions);
  return (
    <ul style={{ listStyle: "none", margin: 0, padding: 0, display: "flex", flexDirection: "column", gap: space.sm }}>
      {rows.map((row, index) => {
        const footer = actions ? cellOf(actions, row, index) : null;
        return (
          <li
            key={rowKey(row, index)}
            style={{
              border: `1px solid ${token.colorBorderSecondary}`,
              borderRadius: layout.cardRadius,
              padding: space.md,
              display: "flex",
              flexDirection: "column",
              gap: space.xs,
              minWidth: 0,
            }}
          >
            {head && (
              <div style={{ fontWeight: fontWeight.semibold, minWidth: 0, overflowWrap: "anywhere" }}>
                {cellOf(head, row, index)}
              </div>
            )}
            {fields.map((col, i) => {
              const value = cellOf(col, row, index);
              if (isBlank(value)) return null;
              return (
                <div key={col.key ?? i} style={{ display: "flex", justifyContent: "space-between", gap: space.md }}>
                  <Typography.Text type="secondary" style={{ flex: "none" }}>
                    {col.title as ReactNode}
                  </Typography.Text>
                  <div style={{ minWidth: 0, textAlign: "end", overflowWrap: "anywhere" }}>{value}</div>
                </div>
              );
            })}
            {!isBlank(footer) && (
              <div style={{ display: "flex", justifyContent: "flex-end", marginTop: space.xs }}>{footer}</div>
            )}
          </li>
        );
      })}
    </ul>
  );
}

/** Holds the table body while the first answer is on its way: "no data" is not known yet. */
function LoadingRows() {
  return <Skeleton active title={false} paragraph={{ rows: 3 }} />;
}

export function ResponsiveTable<T extends object>(props: TableProps<T>) {
  const narrow = !Grid.useBreakpoint().md;
  if (!narrow) {
    const pending = props.loading === true && !props.dataSource?.length;
    return <Table<T> {...props} {...(pending ? { locale: { ...props.locale, emptyText: <LoadingRows /> } } : {})} />;
  }
  const { rowKey } = props;
  const keyOf = (row: T, index: number): Key =>
    typeof rowKey === "function"
      ? rowKey(row, index)
      : typeof rowKey === "string"
        ? ((row as Record<string, unknown>)[rowKey] as Key)
        : index;
  return (
    <RowCards<T>
      rows={props.dataSource ?? []}
      columns={props.columns ?? []}
      rowKey={keyOf}
      loading={props.loading === true}
      empty={props.locale?.emptyText as ReactNode}
    />
  );
}

/** The narrow-aware form of CursorTable: same error / empty states and load more. */
export function ResponsiveCursorTable<T extends object>({
  query,
  rows,
  empty,
  ...tableProps
}: Omit<TableProps<T>, "dataSource" | "locale" | "pagination" | "loading"> & {
  query: CursorListQuery;
  rows: T[];
  /** Non-error empty copy */
  empty?: ReactNode;
}) {
  const err = query.error;
  const isForbidden = typeof err === "object" && err !== null && "status" in err && err.status === 403;
  return (
    <>
      <ResponsiveTable<T>
        pagination={false}
        {...tableProps}
        loading={query.isLoading}
        dataSource={rows}
        locale={{
          emptyText: (
            <TableErrorEmpty isError={query.isError} isForbidden={isForbidden} onRetry={() => void query.refetch()}>
              {empty}
            </TableErrorEmpty>
          ),
        }}
      />
      <LoadMore
        hasNextPage={query.hasNextPage}
        loading={query.isFetchingNextPage}
        isError={query.isFetchNextPageError}
        loadedCount={rows.length}
        onLoadMore={() => void query.fetchNextPage()}
      />
    </>
  );
}

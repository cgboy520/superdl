/** user_id cell: links to the users page with that user's drawer open (?q=<id>&tenant=<id>). */

import { Link } from "@tanstack/react-router";
import type { TableColumnType } from "antd";

export function TenantLink({ id }: { id: number }) {
  return (
    <Link to="/users" search={{ q: String(id), tenant: id }}>
      #{id}
    </Link>
  );
}

/** "User" column factory: user_id → TenantLink. */
export function tenantColumn<T extends { user_id: number }>(title: string, width = 80): TableColumnType<T> {
  return { title, dataIndex: "user_id", width, render: (v: number) => <TenantLink id={v} /> };
}

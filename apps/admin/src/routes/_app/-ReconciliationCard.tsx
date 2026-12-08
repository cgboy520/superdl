/** Daily reconciliation card: billed total against the usage estimate, the difference in red above the threshold, and the instances that differ most; the day is the finance page's ?day=. */

import { Button, Card, Col, DatePicker, Row, Space, Statistic, Table, Tag } from "antd";
import dayjs from "dayjs";
import { useTranslation } from "react-i18next";

import { adminColors } from "@superdl/ui";
import { DataErrorAlert, moneyOr } from "@superdl/ui/components";
import { useCsvExport } from "@superdl/ui";
import { useFormat } from "@superdl/ui";

import { type ReconciliationReport, exportReconciliationCsv, useReconciliation } from "../../api";

export const RECONCILE_DIFF_WARN_PCT = 2;

export function ReconciliationCard({
  day: dayParam,
  onDayChange,
}: {
  /** ?day= (YYYY-MM-DD); omitted = today (the default stays out of the URL) */
  day?: string;
  onDayChange: (day: string) => void;
}) {
  const { t } = useTranslation(["admin", "shared"]);
  const { formatMoney } = useFormat();
  const day = dayParam ? dayjs(dayParam) : dayjs();
  const { data: report, isError, refetch } = useReconciliation(day.format("YYYY-MM-DD"));
  const diffHigh = report != null && report.diff_pct > RECONCILE_DIFF_WARN_PCT;
  const { doExport, exporting } = useCsvExport((_tz, lang) => exportReconciliationCsv(day.format("YYYY-MM-DD"), lang));

  return (
    <Card
      title={t("finance.reconTitle")}
      extra={
        <Space>
          <DatePicker
            value={day}
            onChange={(d) => {
              if (d) onDayChange(d.format("YYYY-MM-DD"));
            }}
            allowClear={false}
            disabledDate={(d) => d.isAfter(dayjs(), "day")}
          />
          <Button onClick={() => void doExport()} loading={exporting}>
            {t("common.exportCsv")}
          </Button>
        </Space>
      }
    >
      {isError && (
        <DataErrorAlert
          style={{ marginBottom: 12 }}
          title={t("common.loadFailed", { ns: "shared" })}
          description={null}
          onRetry={() => void refetch()}
        />
      )}
      <Row gutter={16}>
        <Col xs={24} sm={12} md={8}>
          <Statistic
            title={t("finance.reconBilled")}
            value={moneyOr(formatMoney(report?.billed_total ?? "0.00"), report != null)}
          />
        </Col>
        <Col xs={24} sm={12} md={8}>
          <Statistic
            title={t("finance.reconEstimated")}
            value={moneyOr(formatMoney(report?.estimated_total ?? "0.00"), report != null)}
          />
        </Col>
        <Col xs={24} sm={12} md={8}>
          <Statistic
            title={t("finance.reconDiff")}
            value={report ? report.diff_pct : "—"}
            suffix={report ? "%" : undefined}
            styles={{
              content:
                report == null
                  ? undefined
                  : diffHigh
                    ? { color: adminColors.negative }
                    : { color: adminColors.positive },
            }}
          />
        </Col>
      </Row>
      {report && report.outliers.length > 0 && (
        <Table<ReconciliationReport["outliers"][number]>
          size="small"
          style={{ marginTop: 16 }}
          rowKey="instance_id"
          dataSource={report.outliers}
          pagination={false}
          columns={[
            { title: t("finance.reconInstance"), dataIndex: "instance_id", render: (v: number) => `#${v}` },
            {
              title: t("finance.reconBilled"),
              dataIndex: "billed",
              align: "right",
              render: (v: string) => formatMoney(v),
            },
            {
              title: t("finance.reconEstimated"),
              dataIndex: "estimated",
              align: "right",
              render: (v: string) => formatMoney(v),
            },
            {
              title: t("finance.reconDiff"),
              dataIndex: "diff_pct",
              align: "right",
              render: (v: number) => <Tag color="red">{v}%</Tag>,
            },
          ]}
        />
      )}
    </Card>
  );
}

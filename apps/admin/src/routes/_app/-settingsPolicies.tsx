/** Billing and quota parameters: parameter · current value (edited in place, unit as suffix) · action; one parameter is saved at a time. */

import { useQueryClient } from "@tanstack/react-query";
import { App, Button, Card, Input, Space, Table, Typography } from "antd";
import type { TableColumnsType } from "antd";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import { fontSize, space, useApiErrorText, useFormat } from "@superdl/ui";
import { DataErrorAlert } from "@superdl/ui/components";

import { isApiError, useAdminPolicies, useUpdatePolicies } from "../../api";
import { HelpLink } from "../../components/HelpLink";
import { useAdminRole } from "../../stores/auth";
import { useSettingsCopy } from "./-settingsFields";
import { policyGroups, type PolicyGroup, policyProblem, type PolicySpec } from "./-settingsModel";

interface Row {
  key: string;
  /** Set on the heading row of a group. */
  group?: PolicyGroup;
}

export function PoliciesSection() {
  const { t } = useTranslation(["admin", "shared"]);
  const copy = useSettingsCopy();
  const { currency } = useFormat();
  const errText = useApiErrorText();
  const { message } = App.useApp();
  const writable = useAdminRole() === "admin";
  const qc = useQueryClient();
  const { data, queryKey, isLoading, isError, refetch } = useAdminPolicies();
  const update = useUpdatePolicies();
  const [editing, setEditing] = useState<string | null>(null);
  const [draft, setDraft] = useState("");
  const [problem, setProblem] = useState<string | null>(null);

  const specs: Record<string, PolicySpec | undefined> = data?.specs ?? {};
  const rows: Row[] = policyGroups(Object.keys(specs)).flatMap((g) => [
    { key: `group:${g.group}`, group: g.group },
    ...g.keys.map((key) => ({ key })),
  ]);
  const unitOf = (key: string) => copy.policyUnit(key, currency ?? "");

  const open = (key: string) => {
    setEditing(key);
    setDraft(data?.effective[key] ?? "");
    setProblem(null);
  };
  const close = () => {
    setEditing(null);
    setProblem(null);
  };
  const save = async (key: string) => {
    const spec = specs[key];
    const found = policyProblem(draft, spec);
    if (found) {
      setProblem(t(`settings.policyProblem.${found}`, { min: spec?.min ?? "", max: spec?.max ?? "" }));
      return;
    }
    const next = draft.trim();
    if (next === data?.effective[key]) {
      close();
      return;
    }
    try {
      await update.mutateAsync({ data: { updates: { [key]: next } } });
      message.success(t("settings.saved"));
      close();
      void qc.invalidateQueries({ queryKey });
    } catch (e) {
      setProblem(
        isApiError(e) && e.message_key ? errText(e, t("common.saveFailed")) : t("settings.policyProblem.refused"),
      );
    }
  };

  const span = writable ? 3 : 2;
  const columns: TableColumnsType<Row> = [
    {
      title: t("settings.colParam"),
      key: "param",
      onCell: (row) => ({ colSpan: row.group ? span : 1 }),
      render: (_, row) =>
        row.group ? (
          <Typography.Text strong>{t(`settings.policyGroup.${row.group}`)}</Typography.Text>
        ) : (
          copy.policy(row.key)
        ),
    },
    {
      title: t("settings.colValue"),
      key: "value",
      width: 280,
      onCell: (row) => ({ colSpan: row.group ? 0 : 1 }),
      render: (_, row) =>
        editing === row.key ? (
          <Space orientation="vertical" size={space.xs} style={{ width: "100%" }}>
            <Input
              autoFocus
              size="small"
              aria-label={copy.policy(row.key)}
              status={problem ? "error" : undefined}
              suffix={unitOf(row.key)}
              value={draft}
              disabled={update.isPending}
              onChange={(e) => {
                setDraft(e.target.value);
                setProblem(null);
              }}
              onPressEnter={() => void save(row.key)}
              onKeyDown={(e) => {
                if (e.key === "Escape") close();
              }}
            />
            {problem && (
              <Typography.Text type="danger" style={{ fontSize: fontSize.caption }}>
                {problem}
              </Typography.Text>
            )}
          </Space>
        ) : (
          `${data?.effective[row.key] ?? ""} ${unitOf(row.key)}`.trim()
        ),
    },
  ];
  if (writable) {
    columns.push({
      title: t("settings.colActions"),
      key: "actions",
      width: 140,
      onCell: (row) => ({ colSpan: row.group ? 0 : 1 }),
      render: (_, row) =>
        editing === row.key ? (
          <Space size={space.xs}>
            <Button type="link" size="small" loading={update.isPending} onClick={() => void save(row.key)}>
              {t("settings.save")}
            </Button>
            <Button type="link" size="small" disabled={update.isPending} onClick={close}>
              {t("common.cancel", { ns: "shared" })}
            </Button>
          </Space>
        ) : (
          <Button type="link" size="small" disabled={editing !== null} onClick={() => open(row.key)}>
            {t("settings.change")}
          </Button>
        ),
    });
  }

  return (
    <Card title={t("settings.section.policies")}>
      {isError && (
        <DataErrorAlert
          style={{ marginBottom: space.md }}
          title={t("common.loadFailed", { ns: "shared" })}
          description={null}
          onRetry={() => void refetch()}
        />
      )}
      <Table<Row>
        rowKey="key"
        size="small"
        loading={isLoading}
        pagination={false}
        scroll={{ x: 520 }}
        dataSource={rows}
        columns={columns}
      />
      <Space size={space.md} wrap style={{ marginTop: space.md }}>
        <HelpLink topic="settings.policy">{t("settings.help.policy")}</HelpLink>
        {writable && <Typography.Text type="secondary">{t("settings.effectNow")}</Typography.Text>}
      </Space>
    </Card>
  );
}

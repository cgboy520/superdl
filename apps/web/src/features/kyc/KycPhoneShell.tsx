/** Public frame of the phone-side identity verification pages: top bar without the sign-in entries and one narrow card. */

import { layout } from "@superdl/ui";
import { PageContainer } from "@superdl/ui/components";
import { Card } from "antd";
import type { ReactNode } from "react";
import { useTranslation } from "react-i18next";

import { AppTopBar } from "../../components/layout/AppTopBar";

export function KycPhoneShell({ children }: { children: ReactNode }) {
  const { t } = useTranslation();
  return (
    <div style={{ minHeight: "100vh", display: "flex", flexDirection: "column" }}>
      <AppTopBar variant="public" right={null} />
      <main style={{ flex: 1, padding: `${layout.sectionPaddingY}px ${layout.contentPadding}px` }}>
        <PageContainer width="narrow" title={t("kycScan.title")}>
          <Card>{children}</Card>
        </PageContainer>
      </main>
    </div>
  );
}

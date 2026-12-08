import { defaultDialCode } from "@superdl/ui";
import type { HandleFieldProps } from "@superdl/ui/components";
import { useTranslation } from "react-i18next";

import { useSiteConfig } from "../../api/queries";

const ANY_DIAL_CODE: readonly string[] = [];

/** HandleField settings for this deployment and UI language: a Chinese UI hides the country picker and applies +86 to a national number, other languages show the picker. */
export function useHandleField(): Pick<
  HandleFieldProps,
  "dialCodes" | "defaultDial" | "picker" | "locale" | "dialCodeLabel"
> {
  const { t, i18n } = useTranslation();
  const { data: site } = useSiteConfig();
  const dialCodes = site?.phone_dial_codes ?? ANY_DIAL_CODE;
  return {
    dialCodes,
    defaultDial: defaultDialCode(i18n.language, dialCodes, navigator.language),
    picker: !i18n.language.toLowerCase().startsWith("zh"),
    locale: i18n.language,
    dialCodeLabel: t("login.dialCodeLabel"),
  };
}

/** Admin i18n: the admin namespace, the operator copy keyed by backend codes (ops) and the shared shared/errors; the shell is initAppI18n from @superdl/ui. */
import { initAppI18n, SUPPORTED_LANGS } from "@superdl/ui";

import adminEn from "./locales/en-US/admin.json";
import opsEn from "./locales/en-US/ops.json";
import adminZh from "./locales/zh-CN/admin.json";
import opsZh from "./locales/zh-CN/ops.json";

const i18n = initAppI18n({
  appNs: "admin",
  appResources: { "zh-CN": adminZh, "en-US": adminEn },
  extraNs: { ops: { "zh-CN": opsZh, "en-US": opsEn } },
});

export { SUPPORTED_LANGS };
export type { AppLang } from "@superdl/ui";

export default i18n;

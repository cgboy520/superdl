/** The environment badge follows the deployment the console talks to (`GET /api/admin/v1/deployment`), not the build. */

import { useDeployment } from "../api";

export type AdminEnvironment = "prod" | "nonprod";

/** Environment badge of a deployment's `environment`; null until it is known. */
export function environmentOf(environment: string | null | undefined): AdminEnvironment | null {
  if (!environment) return null;
  return environment === "prod" ? "prod" : "nonprod";
}

export function useEnvironment(): AdminEnvironment | null {
  return environmentOf(useDeployment().data?.environment);
}

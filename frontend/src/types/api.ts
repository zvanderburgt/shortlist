export interface HealthResponse {
  status: "ok" | "degraded" | string;
  version: string;
  auth_mode: string;
  database: "ok" | "error" | string;
  timestamp: string;
}

export type HealthState =
  | { kind: "loading" }
  | { kind: "ok"; data: HealthResponse; checkedAt: Date }
  | { kind: "degraded"; data: HealthResponse; checkedAt: Date }
  | { kind: "offline"; error: string; checkedAt: Date };

export type Phase1View = "profile" | "jobs" | "tailor" | "ops";

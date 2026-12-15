import type { HealthState } from "../types/api";

interface HealthIndicatorProps {
  health: HealthState;
  onRefresh: () => void;
}

export function HealthIndicator({ health, onRefresh }: HealthIndicatorProps) {
  return (
    <button
      type="button"
      className="status"
      onClick={onRefresh}
      title="Refresh system status"
    >
      <i className={health.kind} />
      {health.kind === "ok"
        ? "System online"
        : health.kind === "loading"
          ? "Checking system"
          : "API unavailable"}
    </button>
  );
}

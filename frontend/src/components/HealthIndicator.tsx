import type { HealthState } from "../types/api";

interface HealthIndicatorProps {
  health: HealthState;
  onRefresh: () => void;
}

export function HealthIndicator({ health, onRefresh }: HealthIndicatorProps) {
  let dotClass = "bg-slate-400";
  let pillClass = "border-slate-700 bg-slate-900 text-slate-300";
  let label = "Checking API…";
  let title = "Polling /api/healthz";

  if (health.kind === "ok") {
    dotClass = "bg-emerald-400";
    pillClass = "border-emerald-500/30 bg-emerald-950/60 text-emerald-200";
    label = `API OK · v${health.data.version}`;
    title = `DB: ${health.data.database} | Auth: ${health.data.auth_mode}`;
  } else if (health.kind === "degraded") {
    dotClass = "bg-amber-400";
    pillClass = "border-amber-500/30 bg-amber-950/60 text-amber-200";
    label = `Degraded · DB ${health.data.database}`;
    title = `API v${health.data.version} | Auth: ${health.data.auth_mode}`;
  } else if (health.kind === "offline") {
    dotClass = "bg-rose-400";
    pillClass = "border-rose-500/30 bg-rose-950/60 text-rose-200";
    label = "API Offline";
    title = health.error;
  }

  return (
    <button
      type="button"
      onClick={onRefresh}
      title={`${title} (click to refresh)`}
      className={`inline-flex items-center gap-2 rounded-full border px-3 py-1 text-xs font-medium transition hover:brightness-110 ${pillClass}`}
    >
      <span className={`h-2 w-2 rounded-full ${dotClass}`} aria-hidden="true" />
      <span>{label}</span>
    </button>
  );
}

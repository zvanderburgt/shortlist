import { useState } from "react";
import { HealthIndicator } from "./components/HealthIndicator";
import { useHealth } from "./hooks/useHealth";
import type { HealthState, Phase1View } from "./types/api";

interface NavItem {
  id: Phase1View;
  label: string;
  shortLabel: string;
  sessionHint: string;
  description: string;
  capabilities: string[];
}

const NAV_ITEMS: NavItem[] = [
  {
    id: "profile",
    label: "Profile & Claims",
    shortLabel: "Profile",
    sessionHint: "Phase 1 · Session 2",
    description:
      "Paste resume text, preview and confirm deterministic PII redaction, and curate your verified Source-of-Truth Claims ledger plus search preferences.",
    capabilities: [
      "Deterministic contact-header PII scrub preview before any cloud LLM call",
      "Editable profile_claims grouped by employer_or_context with CLM-* IDs",
      "Target roles, Ontario/Canada-remote rules, and dealbreaker preferences",
    ],
  },
  {
    id: "jobs",
    label: "Jobs",
    shortLabel: "Jobs",
    sessionHint: "Phase 1 · Session 3",
    description:
      "First-class Manual Paste-JD intake for LinkedIn, Indeed, Workday, and public ATS postings with HTML sanitization and explainable Stage 1–2 fit scoring.",
    capabilities: [
      "Plain-text HTML sanitization with untrusted JD prompt isolation",
      "Hard-rule eligibility gate logging explicit filter_reason values",
      "Explainable weighted fit breakdown stored in job_scores",
    ],
  },
  {
    id: "tailor",
    label: "Tailor",
    shortLabel: "Tailor",
    sessionHint: "Phase 1 · Session 4",
    description:
      "Generate claim-traced, zero-fabrication resume bullet diffs with side-by-side original claim comparison, gap flags, and ATS print-to-PDF export.",
    capabilities: [
      "Same-context claim citations (source_claim_id) per proposed bullet",
      "Side-by-side human diff gate with explicit gap flags",
      "Auto-escaped single-column ATS HTML & Markdown print-to-PDF export",
    ],
  },
  {
    id: "ops",
    label: "Ops",
    shortLabel: "Ops",
    sessionHint: "Phase 1 · Live Health",
    description:
      "Runtime health, database status, active auth mode, and upcoming llm_runs token/request/USD guardrail telemetry.",
    capabilities: [
      "Live /api/healthz API + PostgreSQL connectivity probe",
      "Daily token, request, and USD fail-closed cap visibility (Session 2+)",
      "Single-worker homelab footprint monitoring",
    ],
  },
];

function OpsDiagnosticsCard({
  health,
  onRefresh,
}: {
  health: HealthState;
  onRefresh: () => void;
}) {
  return (
    <section className="rounded-xl border border-slate-800 bg-slate-900/70 p-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-sm font-semibold text-slate-100">Live Health Check</h2>
          <p className="text-xs text-slate-400">Endpoint: GET /api/healthz</p>
        </div>
        <button
          type="button"
          onClick={onRefresh}
          className="rounded-lg border border-slate-700 bg-slate-800 px-3 py-1.5 text-xs font-medium text-slate-200 transition hover:bg-slate-700"
        >
          Refresh now
        </button>
      </div>

      <dl className="mt-4 grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <div className="rounded-lg border border-slate-800 bg-slate-950/60 p-3">
          <dt className="text-xs text-slate-400">API Status</dt>
          <dd className="mt-1 font-mono text-sm font-semibold text-slate-100">
            {health.kind === "loading"
              ? "checking…"
              : health.kind === "offline"
                ? "offline"
                : health.data.status}
          </dd>
        </div>

        <div className="rounded-lg border border-slate-800 bg-slate-950/60 p-3">
          <dt className="text-xs text-slate-400">PostgreSQL</dt>
          <dd className="mt-1 font-mono text-sm font-semibold text-slate-100">
            {health.kind === "ok" || health.kind === "degraded" ? health.data.database : "—"}
          </dd>
        </div>

        <div className="rounded-lg border border-slate-800 bg-slate-950/60 p-3">
          <dt className="text-xs text-slate-400">Auth Mode</dt>
          <dd className="mt-1 font-mono text-sm font-semibold text-slate-100">
            {health.kind === "ok" || health.kind === "degraded" ? health.data.auth_mode : "—"}
          </dd>
        </div>

        <div className="rounded-lg border border-slate-800 bg-slate-950/60 p-3">
          <dt className="text-xs text-slate-400">Version</dt>
          <dd className="mt-1 font-mono text-sm font-semibold text-slate-100">
            {health.kind === "ok" || health.kind === "degraded" ? `v${health.data.version}` : "—"}
          </dd>
        </div>
      </dl>

      {health.kind === "offline" && (
        <p className="mt-3 rounded-lg border border-rose-500/30 bg-rose-950/40 px-3 py-2 font-mono text-xs text-rose-200">
          {health.error}
        </p>
      )}
    </section>
  );
}

export function App() {
  const [activeView, setActiveView] = useState<Phase1View>("profile");
  const { health, refresh } = useHealth();

  const currentItem = NAV_ITEMS.find((item) => item.id === activeView) ?? NAV_ITEMS[0];

  return (
    <div className="flex min-h-screen flex-col bg-slate-950 text-slate-100">
      {/* Top navigation header */}
      <header className="sticky top-0 z-20 border-b border-slate-800 bg-slate-950/90 backdrop-blur">
        <div className="mx-auto flex max-w-5xl items-center justify-between gap-4 px-4 py-3">
          <div className="flex items-center gap-3">
            <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-indigo-500/20 font-mono text-sm font-bold text-indigo-300 ring-1 ring-indigo-500/40">
              SL
            </div>
            <div>
              <div className="text-sm font-semibold tracking-tight text-slate-100">Shortlist</div>
              <div className="hidden text-[11px] text-slate-400 sm:block">
                Self-hosted job-search copilot
              </div>
            </div>
          </div>

          {/* Desktop navigation tabs */}
          <nav aria-label="Primary" className="hidden items-center gap-1 md:flex">
            {NAV_ITEMS.map((item) => {
              const isActive = item.id === activeView;
              return (
                <button
                  key={item.id}
                  type="button"
                  onClick={() => setActiveView(item.id)}
                  className={`rounded-lg px-3 py-1.5 text-sm font-medium transition ${
                    isActive
                      ? "bg-indigo-500/20 text-indigo-200 ring-1 ring-indigo-500/40"
                      : "text-slate-300 hover:bg-slate-900 hover:text-slate-100"
                  }`}
                >
                  {item.label}
                </button>
              );
            })}
          </nav>

          <HealthIndicator health={health} onRefresh={refresh} />
        </div>
      </header>

      {/* Main workspace */}
      <main className="mx-auto flex w-full max-w-5xl flex-1 flex-col gap-6 px-4 py-6 pb-24 md:pb-8">
        <section className="rounded-xl border border-slate-800 bg-slate-900/60 p-6">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h1 className="text-xl font-semibold tracking-tight text-slate-50">
              {currentItem.label}
            </h1>
            <span className="rounded-md border border-slate-700 bg-slate-800/80 px-2.5 py-0.5 font-mono text-xs text-slate-300">
              {currentItem.sessionHint}
            </span>
          </div>
          <p className="mt-2 max-w-2xl text-sm leading-relaxed text-slate-300">
            {currentItem.description}
          </p>

          <ul className="mt-5 grid grid-cols-1 gap-3 sm:grid-cols-3">
            {currentItem.capabilities.map((cap) => (
              <li
                key={cap}
                className="rounded-lg border border-slate-800 bg-slate-950/60 p-3.5 text-xs leading-relaxed text-slate-300"
              >
                {cap}
              </li>
            ))}
          </ul>
        </section>

        {activeView === "ops" && <OpsDiagnosticsCard health={health} onRefresh={refresh} />}
      </main>

      {/* Mobile bottom navigation */}
      <nav
        aria-label="Mobile primary"
        className="fixed inset-x-0 bottom-0 z-20 border-t border-slate-800 bg-slate-950/95 backdrop-blur md:hidden"
      >
        <div className="grid grid-cols-4">
          {NAV_ITEMS.map((item) => {
            const isActive = item.id === activeView;
            return (
              <button
                key={item.id}
                type="button"
                onClick={() => setActiveView(item.id)}
                className={`flex flex-col items-center justify-center py-3 text-xs font-medium transition ${
                  isActive
                    ? "border-t-2 border-indigo-400 text-indigo-300"
                    : "border-t-2 border-transparent text-slate-400 hover:text-slate-200"
                }`}
              >
                {item.shortLabel}
              </button>
            );
          })}
        </div>
      </nav>
    </div>
  );
}

export default App;

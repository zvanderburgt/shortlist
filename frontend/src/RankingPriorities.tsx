import { ChevronDown } from "lucide-react";
import { useState } from "react";
import type { Navigate } from "./hooks/useNavigation";
import { api } from "./api";

const names = {
  legacy: "Original fit order",
  qualified: "Best qualified",
  balanced: "Balanced",
  remote: "Remote first",
  pay: "Compensation first",
  growth: "Career growth",
  custom: "Custom",
};
const axes = {
  fit: "Discovery fit",
  role: "Role and work context",
  remote: "Remote work",
  location: "Location and commute",
  pay: "Pay target",
  growth: "Adjacent roles",
};
type Axis = keyof typeof axes;
type Weights = Partial<Record<Axis, number>>;
type Preset = keyof typeof names;
export type Priorities = { preset: Preset; weights?: Weights | null };
export type Presets = Record<Exclude<Preset, "legacy" | "custom">, Weights>;
export type Factors = Partial<Record<Axis, number | null>>;

export function RankingPriorities({
  saved,
  presets,
  refresh,
  navigate,
}: {
  saved: Priorities;
  presets: Presets;
  refresh: () => void;
  navigate?: Navigate;
}) {
  const [draft, setDraft] = useState<Priorities>(saved);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(false);
  const [updated, setUpdated] = useState(false);
  const preset = draft.preset;
  const weights =
    preset === "custom" || preset === "legacy"
      ? (draft.weights ?? presets.balanced)
      : presets[preset];
  const total = Object.values(weights).reduce((sum, n) => sum + n, 0);
  function change(next: Priorities) {
    setDraft(next);
    setUpdated(false);
    setError(false);
  }
  return (
    <details>
      <summary>
        Ranking priorities · {names[saved.preset]} <ChevronDown size={16} />
      </summary>
      <form
        className="stack"
        onSubmit={async (event) => {
          event.preventDefault();
          setBusy(true);
          setError(false);
          try {
            await api("/sources/priorities", draft, "PUT");
            setUpdated(true);
            refresh();
          } catch {
            setError(true);
          } finally {
            setBusy(false);
          }
        }}
      >
        <label>
          Ranking preset
          <select
            value={preset}
            disabled={busy}
            onChange={(e) => {
              const next = e.target.value as Preset;
              change(
                next === "custom"
                  ? { preset: next, weights }
                  : { preset: next },
              );
            }}
          >
            {Object.entries(names).map(([id, label]) => (
              <option key={id} value={id}>
                {label}
              </option>
            ))}
          </select>
        </label>
        {preset !== "legacy" && (
          <>
            <p>
              Adjust any weight to customize the preset. Higher values count
              more. Use zero to ignore a factor.
            </p>
            <div className="review-filters">
              {(Object.keys(axes) as Axis[]).map((key) => (
                <label key={key}>
                  {axes[key]}
                  <input
                    type="number"
                    min={0}
                    max={100}
                    placeholder="0"
                    disabled={busy}
                    value={weights[key] || ""}
                    onChange={(e) => {
                      const n = Number(e.target.value);
                      change({
                        preset: "custom",
                        weights: { ...weights, [key]: n },
                      });
                    }}
                  />
                  <small>
                    {total
                      ? Math.round((100 * (weights[key] ?? 0)) / total)
                      : 0}
                    % of priority
                  </small>
                </label>
              ))}
            </div>
            {!total && (
              <p role="alert">Give at least one factor a positive weight.</p>
            )}
            <small>
              Priority blends discovery fit with desirability. Fit uses the
              available qualification score, local estimate or opportunity tier.
              Desirability uses the other factors. Unknowns count halfway.
              Career growth favours your adjacent roles and pay uses your annual
              CAD target.
            </small>
          </>
        )}
        <small>
          Applies locally to the default sort and future digests without model
          calls. Job Preferences sets hard limits on allowed work arrangements,
          seniority and minimum pay. Changing weights cannot override those
          limits.
        </small>
        {navigate && (
          <div>
            <button
              type="button"
              className="secondary"
              disabled={busy}
              onClick={() => navigate("/experience/preferences")}
            >
              Edit required job preferences
            </button>
          </div>
        )}
        <div className="row">
          <button disabled={busy || !total}>
            {busy ? "Saving…" : "Save priorities"}
          </button>
          {updated && <small role="status">Ranking priorities saved.</small>}
          {error && (
            <small role="alert">Couldn’t save priorities. Try again.</small>
          )}
        </div>
      </form>
    </details>
  );
}

export function FactorDetails({ factors }: { factors?: Factors }) {
  if (!factors)
    return (
      <p>
        Earlier ranking · Only stored fit, role points and advertised work mode
        are available.
      </p>
    );
  return (
    <p>
      {(Object.keys(axes) as Axis[])
        .filter((k) => k !== "fit")
        .map(
          (k) =>
            axes[k] +
            " " +
            (factors[k] == null ? "unknown" : factors[k] + "/100"),
        )
        .join(" · ")}
    </p>
  );
}

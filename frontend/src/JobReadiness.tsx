import { useEffect, useState } from "react";
import { api, readable, type Claim, type Job } from "./api";
import type { Navigate } from "./hooks/useNavigation";

const labels = {
  demonstrated: "Demonstrated",
  mentioned: "Mentioned only",
  missing: "Missing evidence",
  unresolved: "Needs review",
};
type Item = {
  label: string;
  priority: string;
  available: keyof typeof labels;
  example?: string;
  context?: string;
};
type Skills = { matched: string[]; partial: string[]; missing: string[] };
type Readiness = {
  profile_version: number;
  items: Item[];
  complete: boolean;
  estimate?: { tokens: number; usd: string | null };
  fit: null | {
    qualification: number | null;
    preference_fit: number;
    required: Skills;
    preferred: Skills;
    filter_reasons: string[];
  };
};

function score(value?: number | null) {
  return value == null ? "Unknown" : value + "/100";
}

function Fit({ job, result }: { job: Job; result: Readiness }) {
  const saved = job.score.breakdown_json;
  const current = result.fit;
  if (!current)
    return (
      <p>
        This posting lacks complete saved skill data. A local comparison isn’t
        available.
      </p>
    );
  return (
    <div className="stack">
      <div className="columns">
        <div>
          <strong>At intake · Profile v{job.score.profile_version}</strong>
          <p>
            Qualification · {score(saved.qualification)}
            <br />
            Preference fit · {score(saved.preference_fit)}
          </p>
        </div>
        <div>
          <strong>Today · Profile v{result.profile_version}</strong>
          <p>
            Qualification · {score(current.qualification)}
            <br />
            Preference fit · {score(current.preference_fit)}
          </p>
        </div>
      </div>
      {(["required", "preferred"] as const).map((group) => {
        const prior = saved[group];
        const before = (skill: string) => {
          if (prior?.matches?.[skill]) return "matched";
          if (prior?.partial?.[skill]) return "partial";
          if (prior?.related?.[skill]) return "related";
          if (prior?.gaps?.includes(skill)) return "missing";
        };
        const changed = (["matched", "partial", "missing"] as const).flatMap(
          (state) =>
            current[group][state].flatMap((skill) => {
              const old = before(skill);
              return old && old !== state
                ? [skill + " · " + old + " → " + state]
                : [];
            }),
        );
        return (
          <div key={group}>
            <strong>
              {group === "required" ? "Required" : "Preferred"} skills today
            </strong>
            {changed.length > 0 && (
              <p className="info">{changed.join(" · ")}</p>
            )}
            {(["matched", "partial", "missing"] as const).map(
              (state) =>
                current[group][state].length > 0 && (
                  <p key={state}>
                    <span className="capitalize">{state}</span> ·{" "}
                    {current[group][state].join(", ")}
                  </p>
                ),
            )}
            {!Object.values(current[group]).some(
              (values) => values.length > 0,
            ) && <p>No skills extracted.</p>}
          </div>
        );
      })}
      {!!current.filter_reasons.length && (
        <p className="warning">
          Current preference warnings ·{" "}
          {current.filter_reasons.map(readable).join(", ")}
        </p>
      )}
      <small>
        Uses the saved posting and experience permitted for local matching. AI
        assessments of related skills are excluded. Intake scores and
        application results stay unchanged.
      </small>
    </div>
  );
}

export function CostEstimate({
  estimate,
}: {
  estimate: Readiness["estimate"];
}) {
  if (!estimate) return null;
  return (
    <small>
      Build estimate · {estimate.tokens.toLocaleString()} tokens ·{" "}
      {estimate.usd
        ? "about $" + Number(estimate.usd).toFixed(4) + " USD"
        : "no metered price available"}
      . Assumes three passes at their output limits. Shorter responses and
      skipped passes can reduce usage. Repairs and retries can add cost.
    </small>
  );
}

function useLocalCheck<T>(
  path: string,
  active: boolean,
  claims?: Claim[],
  version?: number,
) {
  const [result, set] = useState<T>();
  const [failed, fail] = useState(false);
  const [attempt, retry] = useState(0);
  useEffect(() => {
    set(undefined);
    if (!active) return;
    const controller = new AbortController();
    fail(false);
    api<T>(path, undefined, "GET", controller.signal)
      .then((data) => {
        if (!controller.signal.aborted) set(() => data);
      })
      .catch(() => {
        if (!controller.signal.aborted) fail(true);
      });
    return () => controller.abort();
  }, [path, active, claims, version, attempt]);
  return { result, failed, refresh: () => retry((n) => n + 1) };
}

export function JobReadiness({
  job,
  local,
  navigate,
  claims,
  profileVersion,
  active,
}: {
  job: Job;
  local?: boolean;
  navigate: Navigate;
  claims: Claim[];
  profileVersion: number;
  active: boolean;
}) {
  const { result, failed, refresh } = useLocalCheck<Readiness>(
    "/jobs/" + encodeURIComponent(job.id) + "/readiness",
    active,
    claims,
    profileVersion,
  );
  const [scope, choose] = useState("");
  if (!result)
    return failed ? (
      <button className="secondary" onClick={refresh}>
        Retry local fit and evidence check
      </button>
    ) : (
      <small>Checking current evidence locally…</small>
    );
  const counts = Object.keys(labels) as (keyof typeof labels)[];
  const gaps = result.items.filter((item) => item.available !== "demonstrated");
  const focus = gaps.find((item) => item.priority === "required") ?? gaps[0];
  const roles = claims.filter(
    (c) =>
      c.verified_by_user &&
      ["role", "project"].includes(c.category) &&
      (c.kind === "heading" ||
        (!c.parent_id && !c.experience?.anchor && c.kind !== "stack")),
  );
  return (
    <div className="inset stack">
      <div className="spread">
        <strong>Before you build</strong>
        <button type="button" className="ghost" onClick={refresh}>
          Refresh local check
        </button>
      </div>
      <details>
        <summary>Compare current fit with intake</summary>
        <Fit job={job} result={result} />
      </details>
      <details>
        <summary>
          Résumé evidence · {result.items.length - gaps.length} of{" "}
          {result.items.length} demonstrated
        </summary>
        <div className="stack">
          <small>
            Only approved, citable examples from your résumé sources count here.
            A skill mention alone doesn’t demonstrate work.
          </small>
          {!result.complete && (
            <p>
              Some duties could not be identified reliably. Review the full
              posting.
            </p>
          )}
          {counts.map((status) => {
            const items = result.items.filter(
              (item) => item.available === status,
            );
            if (!items.length) return null;
            return (
              <div key={status}>
                <h3>
                  {labels[status]} · {items.length}
                </h3>
                {items.map((item, i) => (
                  <div key={i}>
                    <p>
                      {item.label} · {readable(item.priority)}
                    </p>
                    {item.example && (
                      <small>
                        {item.context} · {item.example}
                      </small>
                    )}
                  </div>
                ))}
              </div>
            );
          })}
        </div>
      </details>
      {focus && (
        <div className="stack">
          <p>
            <strong>{labels[focus.available]}</strong> · {focus.label}
          </p>
          {roles.length ? (
            <div className="row">
              <label className="min-w-0 w-full">
                Where did you do this work?
                <select value={scope} onChange={(e) => choose(e.target.value)}>
                  <option value="">Choose a role or project</option>
                  {roles.map((role) => (
                    <option key={role.id} value={role.id}>
                      {role.employer_or_context} ·{" "}
                      {role.claim_text.slice(0, 80)}
                    </option>
                  ))}
                </select>
              </label>
              <button
                className="secondary"
                disabled={!roles.some((role) => role.id === scope)}
                onClick={() =>
                  navigate(
                    "/experience/skills#strengthen=" +
                      encodeURIComponent(scope),
                  )
                }
              >
                Strengthen this experience
              </button>
            </div>
          ) : (
            <button
              className="secondary"
              onClick={() => navigate("/experience/import")}
            >
              Add experience
            </button>
          )}
          <small>
            Only add work you can substantiate. You can leave this gap open.
          </small>
        </div>
      )}
      {!local && <CostEstimate estimate={result.estimate} />}
    </div>
  );
}

export function BuildEstimate(
  props: { active: boolean } & ({ job: string } | { listing: string }),
) {
  const path =
    "listing" in props
      ? "/jobs/listings/" + encodeURIComponent(props.listing) + "/estimate"
      : "/jobs/" + encodeURIComponent(props.job) + "/readiness";
  const { result, failed, refresh } = useLocalCheck<
    Pick<Readiness, "estimate">
  >(path, props.active);
  if (!props.active) return null;
  if (failed)
    return (
      <button className="ghost" onClick={refresh}>
        Retry build estimate
      </button>
    );
  if (!result) return <small>Estimating usage locally…</small>;
  return (
    <>
      <CostEstimate estimate={result.estimate} />
      {"listing" in props && result.estimate && (
        <small>Fast scoring, if needed, is additional.</small>
      )}
    </>
  );
}

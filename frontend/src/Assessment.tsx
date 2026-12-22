import { useState } from "react";
import { ChevronDown } from "lucide-react";
import { api, Assessment, Claim, readable, RelatedSkill } from "./api";
import type { Navigate } from "./hooks/useNavigation";

export function Rating({
  assessment,
  fit,
  discovery,
  compact,
}: {
  compact?: boolean;
  assessment?: Assessment;
  fit?: number | null;
  discovery?: "fast" | "estimate";
}) {
  const related = Object.values(assessment?.required?.related ?? {});
  if (fit === -1) return <span className="tag">Excluded</span>;
  if (assessment?.qualification !== undefined)
    return (
      <span className="rating">
        <strong className="score">
          {assessment.qualification === null
            ? "Not enough information to assess qualifications"
            : `Qualification · ${assessment.qualification}/100`}
        </strong>
        {!compact && (
          <>
            <small>
              Qualification measures evidence for the required skills.
            </small>
            <small>Preference fit · {assessment.preference_fit}/100</small>
            {assessment.qualification !== null && (
              <small>
                Required:{" "}
                {Object.keys(assessment.required.matches).length +
                  related.filter((r) => r.credit === 1).length}{" "}
                matched ·{" "}
                {Object.keys(assessment.required.partial ?? {}).length +
                  related.filter((r) => r.credit < 1).length}{" "}
                partial · {assessment.required.gaps.length} gaps
              </small>
            )}
          </>
        )}
      </span>
    );
  if (fit == null)
    return discovery ? null : <span className="tag">Filtered</span>;
  return (
    <span className="score">
      {discovery === "estimate" ? "Provisional estimate" : "Previous score"} ·{" "}
      {fit}/100
    </span>
  );
}

function RelatedEvidence({
  skill,
  match,
  claims,
}: {
  skill: string;
  match: RelatedSkill;
  claims?: Claim[];
}) {
  const [status, setStatus] = useState<"idle" | "saving" | "done" | "error">(
    "idle",
  );
  const source = claims?.find(
    (c) => c.id === match.claim_id && c.verified_by_user,
  );
  return (
    <details>
      <summary>
        {skill} · {match.level} · {match.credit * 100}%{" "}
        <ChevronDown size={16} />
      </summary>
      <p>Model assessment · {match.reason}</p>
      {match.years > 0 && (
        <p>Required duration unverified. Credit capped at 50%.</p>
      )}
      <p>
        {source
          ? [source.employer_or_context, source.claim_text]
              .filter(Boolean)
              .join(" · ")
          : "Confirmed evidence unavailable"}
      </p>
      {status === "done" ? (
        <p role="status">
          Dismissed for future scores. Rerank to update discovery.
        </p>
      ) : (
        <button
          type="button"
          disabled={status === "saving"}
          aria-label={"Dismiss match for " + skill}
          onClick={async () => {
            setStatus("saving");
            try {
              await api(
                "/jobs/related/" + match.key + "/dismiss",
                undefined,
                "POST",
              );
              setStatus("done");
            } catch {
              setStatus("error");
            }
          }}
        >
          Dismiss this match
        </button>
      )}
      {status === "error" && (
        <p role="alert">Could not dismiss this match. Try again.</p>
      )}
    </details>
  );
}

export function Evidence({
  assessment,
  claims,
  navigate,
}: {
  assessment: Assessment;
  claims?: Claim[];
  navigate?: Navigate;
}) {
  return (
    <>
      {assessment.qualification !== undefined && (
        <p>
          Qualification measures required skills backed by confirmed experience.
          Equivalent experience earns full credit, transferable work earns 75%,
          and related work or insufficient documented years earns 50%. Preferred
          skills are scored separately.
        </p>
      )}
      <div className="columns">
        {(["required", "preferred"] as const).map((k) => {
          const skills = assessment[k];
          return (
            <div className="inset stack" key={k}>
              <h3 className="capitalize">{k} skills</h3>
              {skills.ratio === null && (
                <p>No assessable requirements listed</p>
              )}
              {(["matches", "partial"] as const).map((kind) =>
                Object.entries(skills[kind] ?? {}).map(([skill, ids]) => (
                  <details key={kind + skill}>
                    <summary>
                      {skill} · {kind === "matches" ? "matched" : "partial"}{" "}
                      <ChevronDown size={16} />
                    </summary>
                    {kind === "partial" && (
                      <p>Insufficient documented years · 50%</p>
                    )}
                    {ids.map((id) => {
                      const claim = claims?.find(
                        (c) => c.id === id && c.verified_by_user,
                      );
                      return (
                        <p key={id}>
                          {claim
                            ? [claim.employer_or_context, claim.claim_text]
                                .filter(Boolean)
                                .join(" · ")
                            : "Confirmed evidence unavailable"}
                        </p>
                      );
                    })}
                  </details>
                )),
              )}
              {Object.entries(skills.related ?? {}).map(([skill, match]) => (
                <RelatedEvidence
                  key={skill}
                  skill={skill}
                  match={match}
                  claims={claims}
                />
              ))}
              {!!skills.gaps.length && (
                <p>Missing evidence · {skills.gaps.join(", ")}</p>
              )}
            </div>
          );
        })}
      </div>
      {assessment.role && <p>Role fit · {assessment.role}</p>}
      <div className="row">
        {Object.entries(assessment.practical ?? {}).map(([k, v]) => (
          <span className="tag" key={k}>
            {readable(k)} · {v === null ? "unknown" : v ? "match" : "gap"}
          </span>
        ))}
      </div>
      {!!assessment.unknowns?.length && (
        <p>Unknown · {assessment.unknowns.map(readable).join(", ")}</p>
      )}
      {navigate && (
        <div>
          <button
            className="secondary"
            onClick={() => navigate("/experience/skills")}
          >
            Add experience
          </button>
        </div>
      )}
    </>
  );
}

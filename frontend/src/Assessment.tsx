import { ChevronDown } from "lucide-react";
import { Assessment, Claim, readable } from "./api";
import type { Navigate } from "./hooks/useNavigation";

export function Rating({
  assessment,
  fit,
  discovery,
}: {
  assessment?: Assessment;
  fit?: number | null;
  discovery?: "fast" | "estimate";
}) {
  if (fit === -1) return <span className="tag">Excluded</span>;
  if (assessment?.qualification !== undefined)
    return (
      <span className="rating">
        <strong className="score">
          {assessment.qualification === null
            ? "Not enough information to assess qualifications"
            : `Qualification · ${assessment.qualification}/100`}
        </strong>
        <small>Preference fit · {assessment.preference_fit}/100</small>
        {assessment.qualification !== null && (
          <small>
            Required: {Object.keys(assessment.required.matches).length} matched
            · {Object.keys(assessment.required.partial ?? {}).length} partial ·{" "}
            {assessment.required.gaps.length} gaps
          </small>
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
          Partial matches count half. Preferred skills and job preferences are
          shown separately.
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
            onClick={() => navigate("/profile/experience")}
          >
            Add experience
          </button>
        </div>
      )}
    </>
  );
}

import type { Variant } from "./api";

const passes: Record<string, string> = {
  master: "Master resume",
  writer: "Writer",
  reviewer: "Reviewer",
  fit: "Page cuts",
};

const events: Record<string, string> = {
  filtered: "Wording failed local checks",
  optional: "Shorter wording needs your approval",
  superseded: "Another edit took priority",
  review_rejected: "Reviewer declined the edit",
  review_unavailable: "Edit skipped because review was unavailable",
  supported: "Reviewer supported the edit",
};
export function wordingEvent(code: string) {
  return events[code];
}

type Generation = NonNullable<Variant["validation_report_json"]["generation"]>;

export function GenerationDetails({
  generation: g,
}: {
  generation: Generation;
}) {
  if (!g.outcomes) return null;
  return (
    <>
      <p>
        {g.unapproved} unconfirmed records · {g.restricted} verified records
        outside the eligible pool
      </p>
      <p>
        {g.outcomes.candidate_limit ?? 0} outside the candidate limit ·{" "}
        {g.outcomes.not_ranked ?? 0} left unranked · {g.outcomes.duplicate ?? 0}{" "}
        duplicates · {g.omitted_promotions} reviewer priorities omitted
      </p>
      {g.master_reused != null && (
        <p>
          {g.master_reused
            ? "Reused the current master."
            : "Built a new master."}{" "}
          {g.passes?.fit ? (
            <>
              Deep removed {g.removed_sources?.length ?? 0} source records
              {g.removed_intro ? " and the introduction" : ""} for space.
              Estimated height before cuts was {g.before_cut_points} pt.
            </>
          ) : (
            "No cuts needed."
          )}
        </p>
      )}
      {g.pages && g.paper_points && (
        <p>
          {g.mode === "draft"
            ? "Estimated height"
            : g.pages.page_options +
              " page options compared · estimated height"}{" "}
          {g.paper_points.Letter} pt on Letter and {g.paper_points.A4} pt on A4
        </p>
      )}
      {g.elapsed_ms != null && (
        <p>
          Generation took {(g.elapsed_ms / 1000).toFixed(1)} seconds. Usage
          covers completed passes only.
        </p>
      )}
      {Object.entries(g.passes ?? {}).map(([key, pass]) => (
        <p key={key}>
          {passes[key] ?? key} · {pass.model} · {pass.prompt_version} ·{" "}
          {pass.attempts} {pass.attempts === 1 ? "attempt" : "attempts"}
          {pass.repair ? " including repair" : ""} · {pass.input_tokens} input
          and {pass.output_tokens} output tokens · {pass.latency_ms} ms · $
          {pass.cost_usd} recorded
        </p>
      ))}
    </>
  );
}

import { useState } from "react";
import { api, cost, type Run } from "./api";

type Group = {
  compression_arm: "ordinary" | "shared";
  batch_size: number;
  requests: number;
  provider_failures: number;
  format_failures: number;
  attempted_jobs: number;
  succeeded: number;
  validated_batches: number;
  valid_reviews?: number;
  zero_batches: number;
  rejections?: Record<string, number>;
  cost_usd: string;
  tokens_per_valid_review?: number;
  latency_ms: number;
};

export function CompressionComparison({ id, run }: { id: string; run: Run }) {
  const [groups, setGroups] = useState<Group[]>();
  return (
    <details
      onToggle={(event) => {
        if (!event.currentTarget.open || groups) return;
        run("Loading compression comparison", async () => {
          const { aggregates } = await api<{ aggregates: Group[] }>(
            `/sources/runs/${id}/diagnostics`,
          );
          setGroups(
            aggregates
              .filter((g) => g.compression_arm && g.requests)
              .sort(
                (a, b) =>
                  a.batch_size - b.batch_size ||
                  a.compression_arm.localeCompare(b.compression_arm),
              ),
          );
        });
      }}
    >
      <summary>Compression comparison</summary>
      {groups?.length === 0 && (
        <p>
          No eligible comparison batches were sent. Solo and full reviews don’t
          participate.
        </p>
      )}
      {!!groups?.length && (
        <p>
          Compare the same batch size across formats. Counts include provider
          retries. Citation errors are rejected references or quotes, not a
          measure of recommendation quality.
        </p>
      )}
      {groups?.map((g) => {
        const citations = ["passage", "claim_index", "evidence"].reduce(
          (n, key) => n + (g.rejections?.[key] ?? 0),
          0,
        );
        const valid = g.valid_reviews ?? 0;
        const paired = groups.some(
          (other) =>
            other.batch_size === g.batch_size &&
            other.compression_arm !== g.compression_arm,
        );
        return (
          <p key={`${g.batch_size}-${g.compression_arm}`}>
            <strong>
              {g.batch_size} jobs per batch ·{" "}
              {g.compression_arm === "ordinary" ? "Ordinary" : "Shared"}
            </strong>
            {!paired && " · No matching batch in the other format"}
            <br />
            {g.succeeded > g.validated_batches
              ? "Validation data incomplete"
              : `${valid}/${g.attempted_jobs} valid (${Math.round((100 * valid) / g.attempted_jobs)}%)`}
            {` · Requests: ${g.requests} · Citation errors: ${citations} · Zero-valid batches: ${g.zero_batches}`}
            {!!g.provider_failures &&
              ` · Provider errors: ${g.provider_failures}`}
            {!!g.format_failures && ` · Format errors: ${g.format_failures}`}
            <br />
            {valid && g.tokens_per_valid_review != null
              ? `Per valid review: ${Math.round(g.tokens_per_valid_review).toLocaleString()} tokens · ${(g.latency_ms / 1000 / valid).toFixed(1)}s provider time · ${cost(String(Number(g.cost_usd) / valid))} estimated`
              : `Total: ${(g.latency_ms / 1000).toFixed(1)}s provider time · ${cost(g.cost_usd)} estimated`}
          </p>
        );
      })}
    </details>
  );
}

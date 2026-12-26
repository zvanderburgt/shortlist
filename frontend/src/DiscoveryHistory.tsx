import { ErrorNotice } from "./ErrorNotice";
import { useEffect, useState } from "react";
import { api, date, type Claim } from "./api";
import type { Navigate } from "./hooks/useNavigation";

type Goal = { key: string; skill: string };
type Gap = Goal & {
  count: number;
  examples: {
    title: string;
    company: string;
    url?: string;
    first_observed_at: string;
    last_observed_at: string;
  }[];
};

type GapProps = {
  readOnly?: boolean;
  claims?: Claim[];
  navigate?: Navigate;
};

function EvidenceSearch({
  skill,
  claims,
  navigate,
}: {
  skill: string;
  claims: Claim[];
  navigate?: Navigate;
}) {
  const [query, edit] = useState<string>();
  if (query === undefined)
    return (
      <button className="secondary" onClick={() => edit(skill)}>
        Find evidence
      </button>
    );
  const words = query.trim().normalize("NFKC").toLowerCase().split(/\s+/);
  const matches = query.trim()
    ? claims.filter((claim) => {
        const text = [claim.employer_or_context, claim.claim_text]
          .join(" ")
          .normalize("NFKC")
          .toLowerCase();
        return words.every((word) => text.includes(word));
      })
    : [];
  return (
    <div className="stack">
      <label>
        Search your experience for {skill}
        <input
          type="search"
          value={query}
          maxLength={120}
          onChange={(event) => edit(event.target.value)}
        />
      </label>
      <small>
        Local text matches include private and unconfirmed entries. Review the
        facts and permissions before using them.
      </small>
      {query.trim() && (
        <p role="status">
          {matches.length > 10
            ? `Showing 10 of ${matches.length} matches. Refine your search.`
            : matches.length
              ? `${matches.length} ${matches.length === 1 ? "match" : "matches"}`
              : "No matching entries. Try a related term or add your own example in Experience & Skills."}
        </p>
      )}
      {matches.slice(0, 10).map((claim) => (
        <div key={claim.id}>
          <strong>{claim.employer_or_context}</strong>
          <p>{claim.claim_text}</p>
          <small>
            {claim.verified_by_user ? "Confirmed" : "Needs review"}
            {claim.experience?.use === "private" && " · Private"}
          </small>
        </div>
      ))}
      <div className="row">
        {navigate && (
          <button
            className="secondary"
            onClick={() => navigate("/experience/skills")}
          >
            Review in Experience &amp; Skills
          </button>
        )}
        <button className="ghost" onClick={() => edit(undefined)}>
          Close search
        </button>
      </div>
    </div>
  );
}

function GapReport({ claims, navigate, readOnly }: GapProps) {
  const [filters, change] = useState({
    start: "",
    end: "",
    still_missing: false,
  });
  const [items, show] = useState<Gap[]>();
  const [goals, setGoals] = useState<Goal[]>([]);
  const [saving, setSaving] = useState(false);
  const [notice, setNotice] = useState("");
  const [failure, setFailure] = useState("");
  const [error, report] = useState("");
  async function changeGoal(skill: string, enabled: boolean) {
    setSaving(true);
    setNotice("");
    setFailure("");
    try {
      setGoals(
        await api<Goal[]>("/sources/gaps/goal", { skill, enabled }, "PUT"),
      );
      setNotice(
        `${skill} ${enabled ? "added to" : "removed from"} learning goals.`,
      );
    } catch (e) {
      setFailure(
        e instanceof Error ? e.message : "Couldn’t update learning goals.",
      );
    } finally {
      setSaving(false);
    }
  }
  useEffect(() => {
    const controller = new AbortController();
    const params = new URLSearchParams();
    if (filters.start) params.set("start", filters.start);
    if (filters.end) params.set("end", filters.end);
    if (filters.still_missing) params.set("still_missing", "true");
    show(undefined);
    report("");
    api<{ items: Gap[]; goals?: Goal[] }>(
      "/sources/gaps?" + params,
      undefined,
      "GET",
      controller.signal,
    )
      .then((data) => {
        if (controller.signal.aborted) return;
        show(data.items);
        setGoals(data.goals ?? []);
      })
      .catch((e) => {
        if (!controller.signal.aborted) report(e.message);
      });
    return () => controller.abort();
  }, [filters]);
  return (
    <div className="stack">
      {!!goals.length && (
        <div className="stack">
          <h3>Learning goals</h3>
          <small>
            Private reminders stay here across date filters and discovery
            resets. They never count as experience.
          </small>
          {goals.map((goal) => (
            <div className="spread" key={goal.key}>
              <strong>{goal.skill}</strong>
              {!readOnly && (
                <button
                  className="secondary"
                  disabled={saving || !items}
                  aria-label={`Remove ${goal.skill} from learning goals`}
                  onClick={() => changeGoal(goal.skill, false)}
                >
                  Remove
                </button>
              )}
            </div>
          ))}
        </div>
      )}
      {notice && <p role="status">{notice}</p>}
      {failure && <ErrorNotice message={failure} />}
      <p>
        Top 20 skills missing when jobs were first assessed, including expired
        jobs. Each group counts once per skill. Dates use UTC.
      </p>
      <div className="columns">
        <label>
          First observed from
          <input
            type="date"
            disabled={saving}
            value={filters.start}
            onChange={(e) => change({ ...filters, start: e.target.value })}
          />
        </label>
        <label>
          Through
          <input
            type="date"
            disabled={saving}
            value={filters.end}
            onChange={(e) => change({ ...filters, end: e.target.value })}
          />
        </label>
      </div>
      <label className="row">
        <input
          type="checkbox"
          disabled={saving}
          checked={filters.still_missing}
          onChange={(e) =>
            change({ ...filters, still_missing: e.target.checked })
          }
        />
        Still missing from verified experience
      </label>
      {error ? (
        <ErrorNotice message={error} />
      ) : !items ? (
        <p role="status">Loading gaps…</p>
      ) : !items.length ? (
        <p>
          No gaps recorded for this selection. Enable discovery criteria and
          rank jobs to collect observations.
        </p>
      ) : (
        items.map((item) => (
          <details key={item.skill} className="inset">
            <summary>
              {item.skill} · {item.count} {item.count === 1 ? "job" : "jobs"}
            </summary>
            <div className="stack">
              {claims && (
                <EvidenceSearch
                  skill={item.skill}
                  claims={claims}
                  navigate={navigate}
                />
              )}
              {goals.some((goal) => goal.key === item.key) ? (
                <small>In learning goals</small>
              ) : (
                !readOnly && (
                  <button
                    className="secondary"
                    disabled={saving}
                    onClick={() => changeGoal(item.skill, true)}
                  >
                    Add to learning goals
                  </button>
                )
              )}
            </div>
            {item.examples.map((example, i) => (
              <p key={i}>
                {example.url ? (
                  <a
                    href={example.url}
                    target="_blank"
                    rel="noopener noreferrer"
                  >
                    {example.title}
                  </a>
                ) : (
                  example.title
                )}{" "}
                · {example.company}
                <br />
                <small>
                  First observed {date(example.first_observed_at)} · Last
                  observed {date(example.last_observed_at)}
                </small>
              </p>
            ))}
          </details>
        ))
      )}
    </div>
  );
}

const kinds = {
  url: "Posting URL",
  posting_id: "Posting ID",
  company: "Company phrase",
  title: "Title phrase",
};
type Kind = keyof typeof kinds;
type Entry = { kind: Kind; value: string; board_url?: string };
type Review = { entries: Entry[]; duplicates: number; confirmation: string };
type RecordItem = Entry & { id: string };

function description(row: Entry) {
  return [kinds[row.kind], row.board_url, row.value]
    .filter(Boolean)
    .join(" · ");
}

function ExternalPackages({ changed }: { changed: () => void }) {
  const [kind, choose] = useState<Kind>("url");
  const [board, setBoard] = useState("");
  const [text, edit] = useState("");
  const [records, list] = useState<RecordItem[]>([]);
  const [preview, review] = useState<Review>();
  const [busy, wait] = useState(false);
  const [error, report] = useState("");
  const [revision, refresh] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    api<RecordItem[]>("/sources/handled", undefined, "GET", controller.signal)
      .then((data) => {
        if (!controller.signal.aborted) list(data);
      })
      .catch((e) => {
        if (!controller.signal.aborted) report(e.message);
      });
    return () => controller.abort();
  }, [revision]);
  const exact = kind === "url" || kind === "posting_id";
  async function submit(remove?: string) {
    wait(true);
    report("");
    try {
      if (remove) await api("/sources/handled/" + remove, undefined, "DELETE");
      else {
        const entries = text
          .split(/\r?\n/)
          .map((x) => x.trim())
          .filter(Boolean)
          .map((value) => ({
            kind,
            value,
            board_url: kind === "posting_id" ? board : undefined,
          }));
        if (!preview) {
          review(await api<Review>("/sources/handled", { entries }));
          return;
        }
        await api("/sources/handled", {
          entries,
          confirmation: preview.confirmation,
        });
        edit("");
      }
      review(undefined);
      refresh((n) => n + 1);
      changed();
    } catch (e) {
      report(
        e instanceof Error ? e.message : "Could not update external packages.",
      );
    } finally {
      wait(false);
    }
  }
  return (
    <div className="stack">
      <p>
        Record packages built outside Shortlist. Exact URLs and board posting
        IDs hide the whole duplicate group from new recommendations. Phrases
        flag possible matches for review.
      </p>
      <fieldset className="stack" disabled={busy}>
        <label>
          Record type
          <select
            value={kind}
            onChange={(e) => {
              choose(e.target.value as Kind);
              review(undefined);
              edit("");
            }}
          >
            {Object.entries(kinds).map(([key, value]) => (
              <option value={key} key={key}>
                {value}
              </option>
            ))}
          </select>
        </label>
        {kind === "posting_id" && (
          <label>
            Board or feed URL
            <input
              type="url"
              value={board}
              onChange={(e) => {
                setBoard(e.target.value);
                review(undefined);
              }}
            />
          </label>
        )}
        <label>
          One value per line, up to 100
          <textarea
            rows={3}
            value={text}
            onChange={(e) => {
              edit(e.target.value);
              review(undefined);
            }}
          />
        </label>
        {preview ? (
          <>
            <strong>
              {exact ? "Hide exact matches" : "Flag possible matches"} ·{" "}
              {preview.entries.length} new · {preview.duplicates} duplicates
            </strong>
            {preview.entries.map((row, i) => (
              <p key={i}>{description(row)}</p>
            ))}
            <div className="end">
              <button className="ghost" onClick={() => review(undefined)}>
                Cancel
              </button>
              {!!preview.entries.length && (
                <button onClick={() => submit()}>Confirm import</button>
              )}
            </div>
          </>
        ) : (
          <button
            disabled={!text.trim() || (kind === "posting_id" && !board.trim())}
            onClick={() => submit()}
          >
            Review import
          </button>
        )}
        {error && <ErrorNotice message={error} />}
        {records.map((row) => (
          <div className="spread" key={row.id}>
            <span style={{ overflowWrap: "anywhere" }}>{description(row)}</span>
            <button
              className="secondary danger-text"
              aria-label={"Remove " + description(row)}
              onClick={() => {
                if (
                  window.confirm(
                    `Remove ${description(row)}? Matching jobs may appear in recommendations again.`,
                  )
                )
                  submit(row.id);
              }}
            >
              Remove
            </button>
          </div>
        ))}
      </fieldset>
    </div>
  );
}

export function DiscoveryHistory({
  changed,
  readOnly,
  claims,
  navigate,
}: GapProps & {
  changed: () => void;
}) {
  const [gaps, showGaps] = useState(false);
  const [packages, showPackages] = useState(false);
  return (
    <>
      <details
        className="inset"
        onToggle={(e) => showGaps(e.currentTarget.open)}
      >
        <summary>Skill gap history</summary>
        {gaps && (
          <GapReport readOnly={readOnly} claims={claims} navigate={navigate} />
        )}
      </details>
      {!readOnly && (
        <details
          className="inset"
          onToggle={(e) => showPackages(e.currentTarget.open)}
        >
          <summary>External application packages</summary>
          {packages && <ExternalPackages changed={changed} />}
        </details>
      )}
    </>
  );
}

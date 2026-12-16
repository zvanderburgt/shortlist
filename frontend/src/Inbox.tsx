import { Adzuna } from "./Adzuna";
import { useEffect, useState } from "react";
import { api, date } from "./api";

export type Posting = {
  title: string;
  company: string;
  description: string;
  location?: string;
  work_mode?: string;
  url: string;
};
type Page = {
  more: boolean;
  items: {
    id: string;
    source: string;
    links?: { source: string; url: string }[];
    last_seen: string;
    fit?: number | null;
    fit_detail?: {
      rules: number;
      filters: string[];
      points: Record<string, number>;
      matched: string[];
      role: string;
      mode?: string;
      similarity?: number;
      profile_version: number;
    } | null;
    posting: Posting;
  }[];
};

export function Inbox({ score }: { score: (p: Posting) => void }) {
  const [query, search] = useState("");
  const [offset, page] = useState(0);
  const [data, set] = useState<Page>();
  const [failed, fail] = useState(false);
  const [retry, refresh] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    fail(false);
    set(undefined);
    const timer = setTimeout(() => {
      api<Page>(
        "/sources/listings?q=" +
          encodeURIComponent(query) +
          "&offset=" +
          offset,
        undefined,
        "GET",
        controller.signal,
      )
        .then((result) => {
          if (!controller.signal.aborted) set(result);
        })
        .catch(() => {
          if (!controller.signal.aborted) fail(true);
        });
    }, 200);
    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [query, offset, retry]);
  return (
    <section className="card stack">
      <div className="spread">
        <h2>Discovered jobs</h2>
        <button className="secondary" onClick={() => refresh((v) => v + 1)}>
          Refresh
        </button>
      </div>
      <p>
        Ordered by estimated fit. Choose Rank existing jobs in Sources after
        profile changes. Score with Fast extracts requirements and saves a
        detailed assessment in Ranked jobs.
      </p>
      <Adzuna score={score} />
      <label>
        Search by title, company, location or work mode
        <input
          type="search"
          maxLength={120}
          value={query}
          onChange={(e) => {
            search(e.target.value);
            page(0);
          }}
        />
      </label>
      {failed ? (
        <p role="alert">Couldn’t load postings. Try refreshing.</p>
      ) : !data ? (
        <p role="status">Loading postings…</p>
      ) : !data.items.length ? (
        <p>
          {query || offset
            ? "No matches on this page."
            : "No unranked postings yet."}
        </p>
      ) : null}
      {data?.items.map(
        ({
          id,
          posting: p,
          source,
          links,
          last_seen,
          fit,
          fit_detail: detail,
        }) => (
          <details className="inset" key={id}>
            <summary>
              {fit != null && (
                <span className="tag">
                  {fit < 0 ? "Filtered" : fit + " / 100"}
                </span>
              )}{" "}
              <strong>{p.title}</strong> · {source} ·{" "}
              {[p.company, p.location, p.work_mode].filter(Boolean).join(" · ")}
            </summary>
            <div className="stack">
              {detail && (
                <div className="info">
                  <strong>
                    Estimated fit · Profile v{detail.profile_version}
                  </strong>
                  {detail.filters.length > 0 && (
                    <p>
                      Filtered ·{" "}
                      {detail.filters
                        .map((f) => f.replaceAll("_", " "))
                        .join(", ")}
                    </p>
                  )}
                  <p>
                    Rules {detail.rules}/100 · Role {detail.points.role}/45 ·
                    Confirmed terms {detail.points.evidence}/35 · Location{" "}
                    {detail.points.location}/12 · Work mode {detail.points.mode}
                    /8
                  </p>
                  {detail.role && <p>Closest role · {detail.role}</p>}
                  <p>
                    Shared terms · {detail.matched.join(", ") || "None found"}
                  </p>
                  {detail.similarity != null && (
                    <p>
                      {detail.mode} similarity ·{" "}
                      {Math.round(detail.similarity * 100)}% · 75% rules + 25%
                      similarity
                    </p>
                  )}
                </div>
              )}
              <small>
                {source} · Last seen {date(last_seen)}
              </small>
              <p style={{ overflowWrap: "anywhere" }}>{p.description}</p>
              <div className="spread">
                {(links ?? [{ source, url: p.url }]).map((link) => (
                  <a
                    key={link.url}
                    href={link.url}
                    target="_blank"
                    rel="noopener noreferrer"
                  >
                    View on {link.source} ↗
                  </a>
                ))}
                <button onClick={() => score(p)}>Score with Fast</button>
              </div>
            </div>
          </details>
        ),
      )}
      {(offset > 0 || data?.more) && (
        <div className="spread">
          <button
            className="secondary"
            disabled={!offset}
            onClick={() => page(offset - 10)}
          >
            Previous
          </button>
          Page {offset / 10 + 1}
          <button
            className="secondary"
            disabled={!data?.more}
            onClick={() => page(offset + 10)}
          >
            Next
          </button>
        </div>
      )}
    </section>
  );
}

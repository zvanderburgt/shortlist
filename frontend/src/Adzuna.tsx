import { ErrorNotice } from "./ErrorNotice";
import { useState } from "react";
import { api } from "./api";
import type { Posting } from "./Inbox";

type Alert = Omit<Posting, "description">;
export function Adzuna({ score }: { score: (job: Posting) => void }) {
  const [items, set] = useState<Alert[]>();
  const [error, fail] = useState("");
  const [busy, working] = useState(false);
  return (
    <details className="inset">
      <summary>Search Adzuna Canada with your own key</summary>
      <div className="stack">
        <p>
          Optional, on-demand search. Use your{" "}
          <a
            href="https://developer.adzuna.com/"
            target="_blank"
            rel="noreferrer"
          >
            Adzuna account
          </a>{" "}
          on a trusted connection. Shortlist sends your credentials and search
          to Adzuna for this request only. Your plan limits apply.
        </p>
        <form
          className="stack"
          onSubmit={async (e) => {
            e.preventDefault();
            const form = e.currentTarget;
            const body = Object.fromEntries(new FormData(form));
            working(true);
            fail("");
            set(undefined);
            for (const input of form.querySelectorAll<HTMLInputElement>(
              'input[type="password"]',
            ))
              input.value = "";
            try {
              set(
                (await api<{ items: Alert[] }>("/sources/adzuna", body)).items,
              );
            } catch (err) {
              fail(err instanceof Error ? err.message : "Search failed.");
            } finally {
              working(false);
            }
          }}
        >
          <div className="columns">
            <label>
              Adzuna app ID
              <input
                type="password"
                name="app_id"
                required
                autoComplete="off"
                maxLength={256}
              />
            </label>
            <label>
              Adzuna app key
              <input
                type="password"
                name="app_key"
                required
                autoComplete="off"
                maxLength={256}
              />
            </label>
            <label>
              Keywords
              <input name="what" maxLength={120} required />
            </label>
            <label>
              Location in Canada (optional)
              <input name="where" maxLength={120} />
            </label>
          </div>
          <div className="end">
            <button disabled={busy}>
              {busy ? "Searching…" : "Search Adzuna"}
            </button>
          </div>
        </form>
        {error && <ErrorNotice message={error} />}
        {items?.length === 0 && <p>No matches found.</p>}
        {items?.map((job, i) => (
          <div className="inset stack" key={job.url + i}>
            <strong>
              {job.title} · {job.company} · {job.location}
            </strong>
            <div className="spread">
              <a
                href="https://www.adzuna.ca/"
                rel="noreferrer"
                target="_blank"
                style={{
                  display: "inline-block",
                  minWidth: 116,
                  minHeight: 23,
                  fontSize: 28,
                }}
              >
                Adzuna
              </a>
              <a href={job.url} rel="noreferrer" target="_blank">
                Read full posting ↗
              </a>
            </div>
            <details>
              <summary>Paste full description to score</summary>
              <form
                className="stack"
                onSubmit={(e) => {
                  e.preventDefault();
                  const description = String(
                    new FormData(e.currentTarget).get("description"),
                  ).trim();
                  if (description)
                    score({
                      ...job,
                      location: job.location || undefined,
                      description,
                    });
                }}
              >
                <label>
                  Full job description
                  <textarea required name="description" maxLength={50000} />
                </label>
                <p>
                  Only the text you paste, company and title are sent to Fast
                  for extraction.
                </p>
                <div className="end">
                  <button>Score with Fast</button>
                </div>
              </form>
            </details>
          </div>
        ))}
      </div>
    </details>
  );
}

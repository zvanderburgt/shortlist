import { useState } from "react";
import { api, Run } from "./api";
import { limitValue, UsageLimit } from "./UsageLimit";

type Config = {
  mode: "off" | "fast";
  daily_requests: number | null;
  daily_usd: string | null;
  semantic: boolean;
  related_experience: boolean;
  opportunity_review?: boolean;
  screening: "broad" | "balanced" | "strict";
  rescue: boolean;
  newest: boolean;
  include_watch: boolean;
  resume_daily: boolean;
  skip_daily_limits: boolean;
};

export function Matching({ run, onSaved }: { run: Run; onSaved?: () => void }) {
  const [config, setConfig] = useState<Config>();
  const [saved, setSaved] = useState(false);
  const path = "/sources/matching";
  return (
    <details
      onToggle={(event) => {
        if (event.currentTarget.open && !config)
          run("Loading discovery scoring", async () => {
            setConfig((await api<{ config: Config }>(path)).config);
          });
      }}
    >
      <summary>Discovery scoring</summary>
      {config && (
        <form
          key={JSON.stringify(config)}
          onChange={() => setSaved(false)}
          onSubmit={(event) => {
            event.preventDefault();
            const fields = new FormData(event.currentTarget);
            run("Saving discovery scoring", async () => {
              setConfig(
                await api<Config>(
                  path,
                  {
                    mode: fields.get("mode"),
                    opportunity_review:
                      fields.get("mode") === "fast" &&
                      fields.has("opportunity_review"),
                    screening: fields.get("screening"),
                    daily_requests: limitValue(fields, "daily_requests"),
                    daily_usd: limitValue(fields, "daily_usd"),
                    semantic: fields.has("semantic"),
                    related_experience: fields.has("related_experience"),
                    rescue: fields.has("rescue"),
                    newest: fields.has("newest"),
                    include_watch: fields.has("include_watch"),
                    resume_daily: fields.has("resume_daily"),
                    skip_daily_limits: fields.has("skip_daily_limits"),
                  },
                  "PUT",
                ),
              );
              setSaved(true);
              onSaved?.();
            });
          }}
        >
          <label>
            Scoring mode
            <select name="mode" defaultValue={config.mode}>
              <option value="fast">Fast · Recommended</option>
              <option value="off">Local estimates only</option>
            </select>
          </label>
          <p>
            Fast sends eligible jobs’ titles, companies and descriptions to your
            Fast connection. This can incur charges. By default, Shortlist
            scores the extracted requirements locally and reuses them when you
            start an application.
          </p>
          <fieldset>
            <legend>Opportunity review · Experimental</legend>
            <label>
              <input
                type="checkbox"
                name="opportunity_review"
                defaultChecked={config.opportunity_review ?? false}
              />{" "}
              Review eligible jobs in batches with Fast
            </label>
            <p>
              In Fast mode, send job titles, companies, compressed descriptions
              and selected verified claim text with temporary numbers to your
              Fast provider. Shortlist filters contact details and private
              notes. Full reviews send the original description and more
              verified text. Both use your discovery budget.
            </p>
            <p>
              Every eligible job enters the queue, including those needing
              clarification. The Watch checkbox still applies. Keyword scores
              and semantic thresholds do not control access. One automatic full
              review is earned per five initial reviews. You can also request
              one in the Inbox.
            </p>
            <p>
              Minimum fit filters use tiers. Strong 100 · Good 75 · Stretch 50 ·
              Unclear 25 · Weak 0. Save and rank existing jobs to update
              results.
            </p>
          </fieldset>
          <fieldset>
            <legend>Related experience</legend>
            <label>
              <input
                type="checkbox"
                name="related_experience"
                defaultChecked={config.related_experience ?? false}
              />{" "}
              Match transferable skills with Fast
            </label>
            <p>
              For manual assessments and Fast discovery, send verified
              experience and unmatched requirements to your Fast provider.
              Shortlist filters contact details and private notes. Extra
              requests may cost money. Matches affect scores only. Rerank
              existing listings after saving.
            </p>
          </fieldset>
          <fieldset>
            <legend>Semantic screening</legend>
            <label>
              <input
                type="checkbox"
                name="semantic"
                defaultChecked={config.semantic}
              />{" "}
              Prioritise Fast requests with local Model2Vec
            </label>
            <p>
              Screening and previews download a verified model from Hugging Face
              on first use. Job text stays local during screening. Lower
              priorities are deferred, not rejected. If screening is
              unavailable, Fast uses the usual rules.
            </p>
            <label>
              Screening strictness
              <select
                name="screening"
                defaultValue={config.screening ?? "balanced"}
              >
                <option value="broad">Broad · order only</option>
                <option value="balanced">
                  Balanced · defer negative similarity
                </option>
                <option value="strict">Strict · require 0.35 similarity</option>
              </select>
            </label>
            <label>
              <input
                type="checkbox"
                name="rescue"
                defaultChecked={config.rescue ?? true}
              />{" "}
              Check descriptions for weak title matches
            </label>
            <label>
              <input
                type="checkbox"
                name="newest"
                defaultChecked={config.newest}
              />{" "}
              Prefer newer postings on ties
            </label>
            <label>
              <input
                type="checkbox"
                name="include_watch"
                defaultChecked={config.include_watch ?? true}
              />{" "}
              Include Watch jobs in automatic review
            </label>
          </fieldset>
          <div className="columns">
            <UsageLimit
              label="Daily Fast discovery requests"
              name="daily_requests"
              initial={config.daily_requests}
              min={1}
            />
            <UsageLimit
              label="Daily discovery budget (USD)"
              name="daily_usd"
              initial={config.daily_usd}
              min={0.000001}
              step={0.000001}
              max={1000}
            />
          </div>
          <p>
            Unlimited removes only that discovery cap. Fast still stops at 80%
            of each workspace limit set in Ops → Model connection.
          </p>
          <label>
            <input
              type="checkbox"
              name="skip_daily_limits"
              defaultChecked={config.skip_daily_limits}
            />{" "}
            Skip all daily limits for Fast discovery
          </label>
          <p>
            Overrides both discovery and workspace daily limits for manual and
            scheduled runs on any provider. This can incur charges, even after
            switching providers. Usage still counts toward limits for other
            calls. Provider limits and any monthly spending cap still apply.
          </p>
          <label>
            <input
              type="checkbox"
              name="resume_daily"
              defaultChecked={config.resume_daily}
            />{" "}
            Automatically resume unfinished Fast scoring after the daily reset
            (00:00 UTC). This can incur charges each day.
          </label>
          <div className="end">
            <button>Save scoring</button>
          </div>
          {saved && (
            <p role="status">
              Saved. Choose Rank existing jobs or wait for the next discovery
              run.
            </p>
          )}
        </form>
      )}
    </details>
  );
}

import { useState } from "react";
import { api, Run } from "./api";

type Config = {
  mode: "off" | "fast";
  daily_requests: number;
  daily_usd: string;
  semantic: boolean;
  screening: "broad" | "balanced" | "strict";
  rescue: boolean;
  newest: boolean;
  include_watch: boolean;
  resume_daily: boolean;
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
                    ...Object.fromEntries(fields),
                    semantic: fields.has("semantic"),
                    rescue: fields.has("rescue"),
                    newest: fields.has("newest"),
                    include_watch: fields.has("include_watch"),
                    resume_daily: fields.has("resume_daily"),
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
            Fast connection. This can incur charges. Shortlist scores the
            extracted requirements locally and reuses them when you start an
            application.
          </p>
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
              Include Watch jobs after matches
            </label>
          </fieldset>
          <label>
            Daily Fast discovery requests
            <input
              type="number"
              name="daily_requests"
              min="1"
              required
              defaultValue={config.daily_requests}
            />
          </label>
          <label>
            Daily discovery budget (USD)
            <input
              type="number"
              name="daily_usd"
              min="0.000001"
              step="0.000001"
              max="1000"
              required
              defaultValue={config.daily_usd}
            />
          </label>
          <p>
            These limits apply to automatic Fast scoring. Discovery also stops
            at 80% of shared workspace request, token or spending limits.
            Raising the request count here does not raise those limits.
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

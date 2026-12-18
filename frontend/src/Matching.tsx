import { useState } from "react";
import { api, Run } from "./api";

type Config = {
  mode: "off" | "fast";
  daily_requests: number;
  daily_usd: string;
};

export function Matching({ run }: { run: Run }) {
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
                  { ...config, ...Object.fromEntries(fields) },
                  "PUT",
                ),
              );
              setSaved(true);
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
          <label>
            Daily Fast discovery requests
            <input
              type="number"
              name="daily_requests"
              min="1"
              max="1000"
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
            Limits apply only to automatic Fast scoring. Workspace limits still
            apply. Pending jobs are retried on the next ranking run.
          </p>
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

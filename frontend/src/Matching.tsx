import { SettingToggle } from "./SettingToggle";
import { useUnsaved } from "./hooks/useUnsaved";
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
  compare_shared_passages?: boolean;
  screening: "broad" | "balanced" | "strict";
  rescue: boolean;
  newest: boolean;
  include_watch: boolean;
  resume_daily: boolean;
  skip_daily_limits: boolean;
};

export function Matching({
  run,
  onSaved,
  allowance,
}: {
  run: Run;
  allowance?: React.ReactNode;
  onSaved?: () => void;
}) {
  const [config, setConfig] = useState<Config>();
  const [saved, setSaved] = useState(false);
  const [review, setReview] = useState(false);
  const [fast, setFast] = useState(false);
  const [open, setOpen] = useState(false);
  const [dirty, setDirty] = useState(false);
  useUnsaved(dirty);
  const path = "/sources/matching";
  return (
    <>
      <details
        onToggle={(event) => {
          setOpen(event.currentTarget.open);
          if (event.currentTarget.open && !config)
            run("Loading discovery scoring", async () => {
              const { config } = await api<{ config: Config }>(path);
              setConfig(config);
              setReview(!!config.opportunity_review);
              setFast(config.mode === "fast");
            });
        }}
      >
        <summary>
          <h2>Discovery scoring</h2>
        </summary>
        {config && (
          <form
            key={JSON.stringify(config)}
            className="stack"
            onChange={() => {
              setSaved(false);
              setDirty(true);
            }}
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
                      compare_shared_passages: fields.has(
                        "compare_shared_passages",
                      ),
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
                if (!fast) setReview(false);
                setDirty(false);
                setSaved(true);
                onSaved?.();
              });
            }}
          >
            <div className="inset setting-group">
              <label>
                Scoring mode
                <select
                  name="mode"
                  defaultValue={config.mode}
                  onChange={(e) => setFast(e.target.value === "fast")}
                >
                  <option value="fast">Fast · Recommended</option>
                  <option value="off">Local estimates only</option>
                </select>
              </label>
              <p>
                Fast sends job titles, companies and descriptions to your
                provider and may incur charges. Shortlist scores extracted
                requirements locally and reuses them for applications.
              </p>
              <SettingToggle
                title="Opportunity review · Experimental"
                name="opportunity_review"
                disabled={!fast}
                checked={fast && review}
                onChange={(event) => setReview(event.target.checked)}
                description={
                  fast
                    ? "Review eligible jobs in batches. Shares compressed descriptions and selected verified experience with Fast and uses your discovery budget."
                    : "Choose Fast to review jobs in batches. Saving local mode turns off opportunity review."
                }
              />
              {fast && review && (
                <SettingToggle
                  title="Compare description formats"
                  name="compare_shared_passages"
                  defaultChecked={config.compare_shared_passages ?? false}
                  description="Compare ordinary and shared text on same-size batches where sharing would save at least 120 estimated input tokens. Each batch uses just one format. Ordinary text can cost more. See Usage → Discovery runs."
                />
              )}
              <details>
                <summary>How opportunity review works</summary>
                <div className="setting-group">
                  <p>
                    Fast also receives job titles, companies and temporary
                    reference numbers. Full reviews include original
                    descriptions and more verified experience. Shortlist filters
                    contact details and private notes.
                  </p>
                  <p>
                    All eligible jobs enter the queue, including those needing
                    clarification. The Watch setting applies. Keyword scores and
                    semantic thresholds do not restrict access.
                  </p>
                  <p>
                    Every five successful initial reviews earn one automatic
                    full review attempt. Ready unscored jobs go first. Rank
                    unranked jobs skips upgrades. You can also request a full
                    review in the Inbox.
                  </p>
                  <p>
                    Minimum fit uses tiers. Strong 100 · Good 75 · Stretch 50 ·
                    Unclear 25 · Weak 0. Rank existing jobs after saving to
                    update results.
                  </p>
                </div>
              </details>
              <SettingToggle
                title="Related experience"
                name="related_experience"
                defaultChecked={config.related_experience ?? false}
                description="Match transferable skills with Fast for manual assessments and discovery. Sends verified experience and unmatched requirements, filtering contact details and private notes. Extra requests may cost money. Rerank to update scores."
              />
              <SettingToggle
                title="Include Watch jobs in automatic review"
                name="include_watch"
                defaultChecked={config.include_watch ?? true}
                description="Fast can check jobs with missing location or salary details. Turning this off skips new automatic Watch requests. Cached results are still used."
              />
            </div>
            <section className="inset setting-group">
              <h3>Screening &amp; prioritization</h3>
              <SettingToggle
                title="Semantic screening"
                name="semantic"
                defaultChecked={config.semantic}
                description="Prioritize Fast requests with local Model2Vec. First use downloads a verified model from Hugging Face. Screening keeps job text local and defers lower priorities. If unavailable, Fast uses the usual rules."
              />
              <div className="setting-children setting-group screening-options">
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
                    <option value="strict">
                      Strict · require 0.35 similarity
                    </option>
                  </select>
                </label>

                <SettingToggle
                  title="Check descriptions for weak title matches"
                  name="rescue"
                  defaultChecked={config.rescue ?? true}
                />
                <SettingToggle
                  title="Prefer newer postings on ties"
                  name="newest"
                  defaultChecked={config.newest}
                />
              </div>
            </section>
            <section className="inset setting-group">
              <h3>Discovery limits</h3>
              {open && allowance}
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
                Unlimited removes only that discovery cap. Fast still stops at
                80% of each workspace limit set in Settings → Models &amp;
                system → Model connection.
              </p>

              <div className="setting-warning">
                <SettingToggle
                  title="Skip all daily limits for Fast discovery"
                  name="skip_daily_limits"
                  defaultChecked={config.skip_daily_limits}
                  description="May incur charges. Manual and scheduled discovery bypass both workspace and discovery daily limits, even after switching providers. Usage still counts for other calls. Monthly caps and provider limits still apply."
                />
              </div>
              <SettingToggle
                title="Resume unfinished Fast scoring daily"
                name="resume_daily"
                defaultChecked={config.resume_daily}
                description="Restarts at 00:00 UTC and may incur charges each day."
              />
            </section>
            <div className="end">
              {dirty && <small>Unsaved scoring changes</small>}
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
      {(!open || !config) && allowance}
    </>
  );
}

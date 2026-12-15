import { useState } from "react";
import { KeyRound, ShieldCheck } from "lucide-react";
import { api, ApiError } from "./api";

type Rate = { input_per_1m: string; output_per_1m: string };
export interface ConnectionInfo {
  ready: boolean;
  problem: string | null;
  has_key: boolean;
  llm_base_url: string;
  llm_keyless_local: boolean;
  llm_fast_model: string;
  llm_deep_model: string;
  fast_rate: Rate;
  deep_rate: Rate;
  max_daily_tokens: number;
  max_daily_requests: number;
  daily_usd_cap: string;
  monthly_usd_cap: string;
}
const presets = {
  OpenAI: "https://api.openai.com/v1",
  "OpenCode Console": "https://opencode.ai/inference/openai/v1",
  Local: "http://ollama:11434/v1",
  Custom: "",
};
const limits = {
  max_daily_requests: "Requests per day",
  max_daily_tokens: "Tokens per day",
  daily_usd_cap: "Daily USD",
  monthly_usd_cap: "Monthly USD",
};
export function Connection({
  initial,
  done,
  cancel,
  lock,
}: {
  initial: ConnectionInfo;
  done: () => void;
  cancel?: () => void;
  lock: () => void;
}) {
  const [url, setUrl] = useState(initial.llm_base_url);
  const [local, setLocal] = useState(initial.llm_keyless_local);
  const [provider, setProvider] = useState(
    Object.keys(presets).find(
      (k) => presets[k as keyof typeof presets] === url,
    ) || "Custom",
  );
  const [key, setKey] = useState(""),
    [consent, allow] = useState(false),
    [error, setError] = useState(""),
    [testing, busy] = useState(false);
  const [requests, setRequests] = useState(String(initial.max_daily_requests));
  const [models, setModels] = useState({
    fast: initial.llm_fast_model,
    deep: initial.llm_deep_model,
  });
  const [advanced, expand] = useState(
    !initial.daily_usd_cap ||
      !initial.monthly_usd_cap ||
      !initial.max_daily_tokens ||
      Number(initial.daily_usd_cap) <= 0 ||
      Number(initial.monthly_usd_cap) <= 0,
  );
  const reusable = initial.has_key && url === initial.llm_base_url && !local;
  function changeUrl(value: string) {
    setUrl(value);
    setKey("");
    allow(false);
    setModels(
      value === initial.llm_base_url
        ? { fast: initial.llm_fast_model, deep: initial.llm_deep_model }
        : { fast: "", deep: "" },
    );
  }
  async function connect(form: HTMLFormElement) {
    const f = Object.fromEntries(new FormData(form));
    const rate = (s: string) => ({
      input_per_1m: f[s + "In"],
      output_per_1m: f[s + "Out"],
    });
    busy(true);
    setError("");
    try {
      await api("/connection", {
        llm_base_url: url,
        llm_keyless_local: local,
        api_key: local ? "" : key,
        llm_fast_model: f.fast,
        llm_deep_model: f.deep,
        fast_rate: rate("fast"),
        deep_rate: rate("deep"),
        consent,
        max_daily_requests: requests,
        max_daily_tokens: f.max_daily_tokens,
        daily_usd_cap: f.daily_usd_cap,
        monthly_usd_cap: f.monthly_usd_cap,
      });
      setKey("");
      done();
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) {
        lock();
        return;
      }
      setError(
        e instanceof ApiError
          ? e.message
          : "Could not reach Shortlist. Check the server and retry.",
      );
    } finally {
      busy(false);
      allow(false);
    }
  }
  return (
    <main className="setup stack">
      <div className="title">
        <ShieldCheck />
        Shortlist · Private workspace
      </div>
      <section className="card stack">
        <h1>{cancel ? "Model connection" : "Connect your models"}</h1>
        <p>
          Use an OpenAI-compatible chat endpoint. The server stores saved
          credentials encrypted. Testing sends a short JSON check without your
          profile or resume.
        </p>
        {initial.problem && <div className="info">{initial.problem}</div>}
        <form
          onSubmit={(e) => {
            e.preventDefault();
            if (consent && !testing) void connect(e.currentTarget);
          }}
          onChange={(e) => {
            if (e.target.getAttribute("name") !== "consent") allow(false);
          }}
        >
          <fieldset className="stack" disabled={testing}>
            <div className="columns">
              <label>
                Provider
                <select
                  value={provider}
                  onChange={(e) => {
                    const k = e.target.value as keyof typeof presets;
                    setProvider(k);
                    changeUrl(presets[k]);
                    setLocal(k === "Local");
                  }}
                >
                  {Object.keys(presets).map((k) => (
                    <option key={k}>{k}</option>
                  ))}
                </select>
              </label>
              <label>
                API base URL
                <input
                  type="url"
                  placeholder="https://provider.example/v1"
                  value={url}
                  required
                  onChange={(e) => {
                    setProvider("Custom");
                    changeUrl(e.target.value);
                  }}
                />
              </label>
            </div>
            {provider === "OpenCode Console" && (
              <p>
                Use a Console key and chat-compatible model IDs. For general job
                search, choose Console instead of a coding-agent subscription.
              </p>
            )}
            <label className="check">
              <input
                type="checkbox"
                checked={local}
                onChange={(e) => {
                  setLocal(e.target.checked);
                  setKey("");
                }}
              />
              Keyless local service
            </label>
            {local ? (
              <small>
                Use a private address reachable from the API container. No API
                key or custom headers will be sent.
              </small>
            ) : (
              <label>
                <span>
                  <KeyRound size={16} />
                  API key
                </span>
                <input
                  type="password"
                  autoComplete="new-password"
                  value={key}
                  onChange={(e) => setKey(e.target.value)}
                  required={!reusable}
                  placeholder={
                    reusable
                      ? "Leave blank to keep the current key"
                      : "Enter a new provider key"
                  }
                />
                <small>
                  Changing the endpoint clears the key and drops saved headers.
                </small>
              </label>
            )}
            <div className="columns">
              {(["fast", "deep"] as const).map((s) => (
                <fieldset key={s} className="stack inset">
                  <label>
                    {s === "fast" ? "Fast model" : "Deep model"}
                    <input
                      name={s}
                      value={models[s]}
                      onChange={(e) =>
                        setModels({ ...models, [s]: e.target.value })
                      }
                      placeholder="Provider model ID"
                      required
                      maxLength={128}
                    />
                  </label>
                  <div className="columns">
                    {(["In", "Out"] as const).map((d) => (
                      <label key={d}>
                        {d === "In" ? "Input" : "Output"} USD
                        <input
                          key={url + ":" + models[s] + ":" + local}
                          aria-label={s + " " + d + " USD per million tokens"}
                          type="number"
                          min="0"
                          step="any"
                          required
                          name={s + d}
                          defaultValue={
                            local
                              ? "0"
                              : url === initial.llm_base_url &&
                                  models[s] === initial[`llm_${s}_model`]
                                ? initial[`${s}_rate`][
                                    d === "In"
                                      ? "input_per_1m"
                                      : "output_per_1m"
                                  ]
                                : ""
                          }
                        />
                      </label>
                    ))}
                  </div>
                </fieldset>
              ))}
            </div>
            <small>
              Rates per million tokens. Check both prices when changing models.
              Enter 0 only for free models.
            </small>
            <div className="columns">
              <label>
                Requests per day
                <input
                  type="number"
                  name="max_daily_requests"
                  min="0"
                  required
                  value={requests}
                  onChange={(e) => setRequests(e.target.value)}
                />
              </label>
              {Number(requests) === 0 && (
                <button
                  className="secondary self-end"
                  type="button"
                  onClick={() => {
                    setRequests("20");
                    allow(false);
                  }}
                >
                  Use 20 requests per day
                </button>
              )}
            </div>
            <details
              open={advanced}
              onToggle={(e) => expand(e.currentTarget.open)}
            >
              <summary>Token and USD limits {advanced ? "−" : "+"}</summary>
              <div className="columns">
                {(
                  [
                    "max_daily_tokens",
                    "daily_usd_cap",
                    "monthly_usd_cap",
                  ] as const
                ).map((k) => (
                  <label key={k}>
                    {limits[k]}
                    <input
                      name={k}
                      type="number"
                      step={k.startsWith("max") ? "1" : "any"}
                      min="0"
                      required
                      defaultValue={initial[k]}
                    />
                  </label>
                ))}
              </div>
            </details>
            <p>
              {Number(requests) === 0
                ? "Your daily request cap is zero. Enter a positive cap to enable testing. "
                : ""}
              All limits must be positive. Tests count against the limits shown
              and may incur provider charges.
            </p>
            <label className="check">
              <input
                type="checkbox"
                name="consent"
                checked={consent}
                onChange={(e) => allow(e.target.checked)}
              />
              I agree to test each distinct model once and save only if both
              pass.
            </label>
            {error && (
              <div className="warning" role="alert">
                {error}
              </div>
            )}
            <div className="end">
              {cancel && (
                <button className="secondary" type="button" onClick={cancel}>
                  Cancel
                </button>
              )}
              <button disabled={!consent || Number(requests) <= 0}>
                {testing ? "Testing connection…" : "Test & save"}
              </button>
            </div>
          </fieldset>
        </form>
      </section>
    </main>
  );
}

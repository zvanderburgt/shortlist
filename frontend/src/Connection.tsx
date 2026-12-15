import { useEffect, useRef, useState } from "react";
import { KeyRound, ShieldCheck } from "lucide-react";
import { api, ApiError } from "./api";

import {
  ModelField,
  type Model,
  type Rate,
  type Selection,
} from "./ModelField";
export interface ConnectionInfo {
  ready: boolean;
  problem: string | null;
  has_key: boolean;
  llm_base_url: string;
  llm_keyless_local: boolean;
  llm_fast_model: string;
  llm_deep_model: string;
  llm_fast_thinking?: string;
  llm_deep_thinking?: string;
  fast_source?: string | null;
  deep_source?: string | null;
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
  OpenRouter: "https://openrouter.ai/api/v1",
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
  const saved = {
    fast: {
      id: initial.llm_fast_model,
      mode: initial.llm_fast_thinking ?? "default",
    },
    deep: {
      id: initial.llm_deep_model,
      mode: initial.llm_deep_thinking ?? "default",
    },
  };
  const [models, setModels] =
    useState<Record<"fast" | "deep", Selection>>(saved);
  const [catalog, setCatalog] = useState<Model[]>([]);
  const [manual, setManual] = useState(new Map<string, Rate>());
  const [looking, setLooking] = useState(false);
  const [notice, notify] = useState("");
  const [ready, setReady] = useState(true);
  const [refresh, reload] = useState(0);
  const pasted = useRef(false);
  const active = useRef<AbortController | null>(null);
  const [advanced, expand] = useState(
    !initial.daily_usd_cap ||
      !initial.monthly_usd_cap ||
      !initial.max_daily_tokens ||
      Number(initial.daily_usd_cap) <= 0 ||
      Number(initial.monthly_usd_cap) <= 0,
  );
  const reusable = initial.has_key && url === initial.llm_base_url && !local;
  const canList = Boolean(url && (local || reusable || key.trim()));
  const staleMode = Object.values(models).some(
    ({ id, mode }) =>
      mode !== "default" &&
      !catalog.find((m) => m.id === id)?.modes.includes(mode),
  );
  function clearList() {
    active.current?.abort();
    setCatalog([]);
    notify("");
    setLooking(false);
    allow(false);
  }
  function changeUrl(value: string, complete = false) {
    clearList();
    setUrl(value);
    setReady(complete);
    setKey("");
    setManual(new Map());
    setModels(
      value === initial.llm_base_url
        ? saved
        : {
            fast: { id: "", mode: "default" },
            deep: { id: "", mode: "default" },
          },
    );
  }

  // Only a completed paste, blur, saved connection or explicit refresh starts a lookup.
  useEffect(() => {
    if (!ready || !canList) return;
    const request = new AbortController();
    active.current = request;
    setLooking(true);
    notify("");
    allow(false);
    const timer = setTimeout(async () => {
      try {
        const result = await api<{ models: Model[] }>(
          "/connection/models",
          {
            llm_base_url: url,
            llm_keyless_local: local,
            api_key: local ? "" : key.trim(),
          },
          "POST",
          request.signal,
        );
        if (request.signal.aborted) return;
        setCatalog(result.models);
        notify(
          result.models.length +
            (result.models.length === 1 ? " model" : " models") +
            " available. Search by ID below.",
        );
        allow(false);
      } catch (e) {
        if (request.signal.aborted) return;
        if (e instanceof ApiError && e.status === 401) {
          lock();
          return;
        }
        setCatalog([]);
        notify(
          e instanceof ApiError
            ? e.message
            : "Cannot load models. Enter model IDs and rates manually.",
        );
      } finally {
        if (!request.signal.aborted) setLooking(false);
      }
    }, 0);
    return () => {
      clearTimeout(timer);
      request.abort();
    };
  }, [ready, canList, url, local, key, refresh]);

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
        llm_fast_thinking: f.fastMode,
        llm_deep_thinking: f.deepMode,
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
            if (consent && !testing && !looking && !staleMode)
              void connect(e.currentTarget);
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
                    changeUrl(presets[k], true);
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
                  onBlur={() => setReady(true)}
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
                  clearList();
                  setReady(true);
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
                  onPaste={() => {
                    pasted.current = true;
                  }}
                  onChange={(e) => {
                    clearList();
                    setKey(e.target.value);
                    setReady(
                      pasted.current ||
                        (e.nativeEvent as InputEvent).inputType ===
                          "insertFromPaste",
                    );
                    pasted.current = false;
                  }}
                  onBlur={() => setReady(true)}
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
            <div className="spread">
              <small role="status">
                {looking
                  ? "Loading models…"
                  : notice ||
                    "Paste a key or leave the key field to list models. Listing does not run inference."}
              </small>
              <button
                className="secondary"
                type="button"
                disabled={!canList || looking}
                onClick={() => {
                  setReady(true);
                  reload((v) => v + 1);
                }}
              >
                Refresh models
              </button>
            </div>
            <div className="columns">
              {(["fast", "deep"] as const).map((slot) => {
                const selected = models[slot];
                const found = catalog.find((m) => m.id === selected.id);
                const override = manual.get(selected.id);
                const priorSlot =
                  url === initial.llm_base_url
                    ? (["fast", "deep"] as const).find(
                        (s) => saved[s].id === selected.id,
                      )
                    : undefined;
                const prior = priorSlot && initial[`${priorSlot}_rate`];
                const rate = override ??
                  found?.rate ??
                  prior ?? { input_per_1m: "", output_per_1m: "" };
                const source = override
                  ? "Manual"
                  : (found?.source ??
                    (priorSlot && prior?.input_per_1m
                      ? (initial[`${priorSlot}_source`] ?? "Configured")
                      : null));
                return (
                  <ModelField
                    key={slot + url}
                    slot={slot}
                    selection={selected}
                    options={catalog}
                    rate={rate}
                    source={source}
                    change={(value) => {
                      allow(false);
                      setModels((prev) => ({ ...prev, [slot]: value }));
                    }}
                    edit={(value) => {
                      allow(false);
                      setManual((prev) =>
                        new Map(prev).set(selected.id, value),
                      );
                    }}
                  />
                );
              })}
            </div>
            <small>
              Base estimates exclude cache discounts, context tiers and time
              multipliers. Reasoning can add output tokens. Enter zero only for
              free models.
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
              I agree to test each distinct model and thinking combination once
              and save only if both pass.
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
              <button
                disabled={
                  looking || staleMode || !consent || Number(requests) <= 0
                }
              >
                {testing ? "Testing connection…" : "Test & save"}
              </button>
            </div>
          </fieldset>
        </form>
      </section>
    </main>
  );
}

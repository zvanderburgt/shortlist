import { useEffect, useRef, useState } from "react";
import { KeyRound, ShieldCheck } from "lucide-react";
import { Device } from "./Device";
import { ChatGPT, ManageUsage } from "./ChatGPT";
import { api, ApiError } from "./api";

import {
  ModelField,
  type Model,
  type Rate,
  type Selection,
} from "./ModelField";
interface ProviderInfo {
  codex_device?: boolean;
  chatgpt?: boolean;
  has_key: boolean;
  llm_base_url: string;
  llm_keyless_local: boolean;
}
export interface ConnectionInfo extends ProviderInfo {
  deep_provider?: ProviderInfo | null;
  ready: boolean;
  problem: string | null;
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
  "Codex · Device code": "codex",
  ChatGPT: "chatgpt",
  OpenAI: "https://api.openai.com/v1",
  "OpenCode Go": "https://opencode.ai/inference/go/openai/v1",
  "OpenCode Console": "https://opencode.ai/inference/openai/v1",
  OpenRouter: "https://openrouter.ai/api/v1",
  Local: "http://ollama:11434/v1",
  Custom: "",
};
const providerLabels: Record<string, string> = {
  "Codex · Device code": "ChatGPT via Codex · Device code",
  ChatGPT: "ChatGPT direct · Browser callback",
  "OpenCode Go": "OpenCode Go · Subscription",
  "OpenCode Console": "OpenCode Console · Pay as you go",
  OpenAI: "OpenAI API · API key",
};
const limits = {
  max_daily_requests: "Requests per day",
  max_daily_tokens: "Tokens per day",
  daily_usd_cap: "Daily USD",
  monthly_usd_cap: "Monthly USD",
};
function ProviderPanel({
  initial,
  deep,
  shared,
  allow,
  lock,
  block,
}: {
  initial: ConnectionInfo;
  deep: boolean;
  shared: boolean;
  allow: (value: boolean) => void;
  lock: () => void;
  block: (value: boolean) => void;
}) {
  const account = deep ? "deep" : "fast";
  const slots: ("fast" | "deep")[] = shared ? ["fast", "deep"] : [account];
  const priorProvider = deep ? initial.deep_provider : initial;
  const originalUrl = priorProvider?.codex_device
    ? "codex"
    : priorProvider?.chatgpt
      ? "chatgpt"
      : (priorProvider?.llm_base_url ?? "");
  const [connected, setConnected] = useState(false);
  const [url, setUrl] = useState(originalUrl);
  const [local, setLocal] = useState(priorProvider?.llm_keyless_local ?? false);
  const [provider, setProvider] = useState(
    Object.keys(presets).find(
      (k) => presets[k as keyof typeof presets] === url,
    ) || "Custom",
  );
  const [key, setKey] = useState("");
  const device = provider === "Codex · Device code";
  const plan = device || provider === "ChatGPT";
  const go =
    url.replace(/\/+$/, "").replace(/\/chat\/completions$/, "") ===
    presets["OpenCode Go"];
  const Login = device ? Device : ChatGPT;
  const saved = {
    fast: {
      id: initial.llm_fast_model,
      mode: initial.llm_fast_thinking ?? "default",
    },
    deep: {
      id: deep === Boolean(initial.deep_provider) ? initial.llm_deep_model : "",
      mode:
        deep === Boolean(initial.deep_provider)
          ? (initial.llm_deep_thinking ?? "default")
          : "default",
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
  const reusable = priorProvider?.has_key && url === originalUrl && !local;
  const canList = plan
    ? connected
    : Boolean(url && (local || reusable || key.trim()));
  const staleMode = slots
    .map((s) => models[s])
    .some(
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
    setConnected(false);
    setUrl(value);
    setReady(complete);
    setKey("");
    setManual(new Map());
    setModels(
      value === originalUrl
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
        const result = await api<{
          models: Model[];
          go_usage?: Record<string, number>;
        }>(
          "/connection/models" + (deep ? "?slot=deep" : ""),
          {
            ...(device
              ? { codex_device: true }
              : plan
                ? { chatgpt: true }
                : {
                    llm_base_url: url,
                    llm_keyless_local: local,
                    api_key: local ? "" : key.trim(),
                  }),
          },
          "POST",
          request.signal,
        );
        if (request.signal.aborted) return;
        setCatalog(result.models);
        notify(
          result.models.length +
            (result.models.length === 1 ? " model" : " models") +
            (plan || go ? " available." : " available. Search by ID below.") +
            (result.go_usage
              ? " Go usage · " +
                Object.entries(result.go_usage)
                  .map(([k, v]) => k + " " + v + "%")
                  .join(", ")
              : ""),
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
            : go
              ? "Cannot load Go models. Check your subscription and refresh."
              : plan
                ? "Cannot load ChatGPT models. Try refreshing."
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

  useEffect(
    () => block(looking || staleMode || (plan && !connected)),
    [looking, staleMode, plan, connected, block],
  );
  return (
    <>
      <h2>
        {shared
          ? "Provider for both models"
          : deep
            ? "Deep provider"
            : "Fast provider"}
      </h2>
      <input
        type="hidden"
        name={account + "Provider"}
        value={device ? "device" : plan ? "plan" : local ? "local" : "api"}
      />
      <div className="columns">
        <label>
          {shared ? "Provider" : deep ? "Deep provider" : "Fast provider"}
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
              <option key={k} value={k}>
                {providerLabels[k] ?? k}
              </option>
            ))}
          </select>
        </label>
        {!plan && (
          <label>
            {shared
              ? "API base URL"
              : deep
                ? "Deep API base URL"
                : "Fast API base URL"}
            <input
              name={account + "Url"}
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
        )}
      </div>
      {plan ? (
        <Login
          slot={account}
          lock={lock}
          change={(value) => {
            clearList();
            setConnected(value);
            if (value) reload((v) => v + 1);
          }}
        />
      ) : (
        <>
          {go && (
            <p>
              Turn off <strong>Use balance</strong> in OpenCode before testing
              to prevent pay-as-you-go charges. Shortlist tracks Go requests and
              tokens. Its USD caps cannot cover provider overages. Go is
              designed for coding agents and may reject job-search requests.
            </p>
          )}
          {provider === "OpenCode Console" && (
            <p>
              Console bills API usage separately. Choose OpenCode Go to use your
              subscription.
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
              Use a private address reachable from the API container. No API key
              or custom headers will be sent.
            </small>
          ) : (
            <label>
              <span>
                <KeyRound size={16} />
                {shared ? "API key" : deep ? "Deep API key" : "Fast API key"}
              </span>
              <input
                name={account + "Key"}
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
        </>
      )}
      <div className="spread">
        <small role="status">
          {looking
            ? "Loading models…"
            : notice ||
              (plan
                ? "Sign in to list available models."
                : "Paste a key or leave the key field to list models. Listing does not run inference.")}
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
        {slots.map((slot) => {
          const selected = models[slot];
          const found = catalog.find((m) => m.id === selected.id);
          const override = manual.get(selected.id);
          const priorSlot =
            url === originalUrl
              ? slots.find((s) => saved[s].id === selected.id)
              : undefined;
          const prior = priorSlot && initial[`${priorSlot}_rate`];
          const configured =
            priorSlot && initial[`${priorSlot}_source`] === "Configured" && !key
              ? prior
              : undefined;
          const rate = override ??
            configured ??
            found?.rate ??
            prior ?? { input_per_1m: "", output_per_1m: "" };
          const source = override
            ? "Manual"
            : configured
              ? "Configured"
              : (found?.source ??
                (priorSlot && prior?.input_per_1m
                  ? (initial[`${priorSlot}_source`] ?? "Configured")
                  : null));
          return (
            <ModelField
              plan={plan || go}
              go={go}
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
                setManual((prev) => new Map(prev).set(selected.id, value));
              }}
            />
          );
        })}
      </div>
      {!plan && !go && (
        <small>
          Base estimates exclude cache discounts, context tiers and time
          multipliers. Reasoning can add output tokens. Enter zero only for free
          models.
        </small>
      )}
    </>
  );
}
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
  const [shared, setShared] = useState(!initial.deep_provider);
  const [fastBlocked, blockFast] = useState(false);
  const [deepBlocked, blockDeep] = useState(false);
  const blocked = fastBlocked || (!shared && deepBlocked);
  const [consent, allow] = useState(false),
    [error, setError] = useState(""),
    [testing, busy] = useState(false);
  const [requests, setRequests] = useState(String(initial.max_daily_requests));
  const [advanced, expand] = useState(
    !initial.daily_usd_cap ||
      !initial.monthly_usd_cap ||
      !initial.max_daily_tokens ||
      Number(initial.daily_usd_cap) <= 0 ||
      Number(initial.monthly_usd_cap) <= 0,
  );
  async function connect(form: HTMLFormElement) {
    const f = Object.fromEntries(new FormData(form));
    function providerFields(slot: string) {
      const kind = f[slot + "Provider"];
      return kind === "device"
        ? { codex_device: true }
        : kind === "plan"
          ? { chatgpt: true }
          : {
              llm_base_url: f[slot + "Url"],
              llm_keyless_local: kind === "local",
              api_key: f[slot + "Key"] ?? "",
            };
    }
    const rate = (s: string) => ({
      input_per_1m: f[s + "In"] ?? "0",
      output_per_1m: f[s + "Out"] ?? "0",
    });
    busy(true);
    setError("");
    try {
      await api("/connection", {
        ...providerFields("fast"),
        deep_provider: shared ? null : providerFields("deep"),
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
          Fast extracts resume details and job requirements. Deep tailors your
          resume. Use one provider for both, or uncheck the box to mix
          providers.
        </p>
        <p>
          Using ChatGPT on a remote server? Choose{" "}
          <strong>ChatGPT via Codex</strong> to sign in with a device code. No
          SSH tunnel is needed. <strong>ChatGPT direct</strong> uses a browser
          callback. OpenAI API keys are billed separately.
        </p>
        {initial.problem && <div className="info">{initial.problem}</div>}
        <form
          onSubmit={(e) => {
            e.preventDefault();
            if (consent && !testing && !blocked) void connect(e.currentTarget);
          }}
          onChange={(e) => {
            if (e.target.getAttribute("name") !== "consent") allow(false);
          }}
        >
          <fieldset className="stack" disabled={testing}>
            <label className="check">
              <input
                type="checkbox"
                checked={shared}
                onChange={(e) => setShared(e.target.checked)}
              />
              Use the same provider and credentials for Fast and Deep
            </label>
            <ProviderPanel
              initial={initial}
              deep={false}
              shared={shared}
              allow={allow}
              lock={lock}
              block={blockFast}
            />
            {!shared && (
              <ProviderPanel
                initial={initial}
                deep
                shared={false}
                allow={allow}
                lock={lock}
                block={blockDeep}
              />
            )}
            <h2>Shared limits</h2>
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
              and may use ChatGPT credits or incur API charges. Tests send a
              short JSON check without your profile or resume.
            </p>
            <label className="check">
              <input
                type="checkbox"
                name="consent"
                checked={consent}
                onChange={(e) => allow(e.target.checked)}
              />
              I agree to test each provider’s distinct model and thinking
              combination once and save only if both pass.
            </label>
            {error && (
              <div className="warning" role="alert">
                {error} {error.includes("ChatGPT") && <ManageUsage />}
              </div>
            )}
            <div className="end">
              {cancel && (
                <button className="secondary" type="button" onClick={cancel}>
                  Cancel
                </button>
              )}
              <button disabled={blocked || !consent || Number(requests) <= 0}>
                {testing ? "Testing connection…" : "Test & save"}
              </button>
            </div>
          </fieldset>
        </form>
      </section>
    </main>
  );
}

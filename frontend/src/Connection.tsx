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
type Slot = "fast" | "deep";
const slots: Slot[] = ["fast", "deep"];
interface ProviderInfo {
  registration?: Slot | null;
  codex_device?: boolean;
  chatgpt?: boolean;
  has_key: boolean;
  llm_base_url: string;
  llm_keyless_local: boolean;
}
export interface ConnectionInfo extends ProviderInfo {
  providers?: Record<string, ProviderInfo>;
  fast_id?: string;
  deep_id?: string;
  ready: boolean;
  problem: string | null;
  llm_fast_model: string;
  llm_deep_model: string;
  high_claim_limits?: { tokens: number; seconds: number };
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
type Entry = {
  id: string;
  url: string;
  local: boolean;
  secret: string;
  registration?: Slot;
  original?: ProviderInfo;
  connected: boolean;
  looking: boolean;
  catalog: Model[];
  manual: Map<string, Rate>;
};
function entry(id: string, info?: ProviderInfo): Entry {
  return {
    id,
    url: info?.codex_device
      ? "codex"
      : info?.chatgpt
        ? "chatgpt"
        : (info?.llm_base_url ?? presets.OpenAI),
    local: info?.llm_keyless_local ?? false,
    secret: "",
    registration: info?.registration ?? undefined,
    original: info,
    connected: false,
    looking: false,
    catalog: [],
    manual: new Map(),
  };
}
function preset(url: string) {
  return (
    Object.keys(presets).find(
      (k) => presets[k as keyof typeof presets] === url,
    ) ?? "Custom"
  );
}
function isGo(url: string) {
  return (
    url.replace(/\/+$/, "").replace(/\/chat\/completions$/, "") ===
    presets["OpenCode Go"]
  );
}
function reusable(e: Entry) {
  return e.original?.has_key && e.url === e.original.llm_base_url && !e.local;
}
function usable(e: Entry) {
  return e.registration
    ? e.connected
    : Boolean(e.url && (e.local || reusable(e) || e.secret.trim()));
}
function fields(e: Entry) {
  if (e.registration)
    return {
      registration: e.registration,
      ...(e.url === "codex" ? { codex_device: true } : { chatgpt: true }),
    };
  return {
    llm_base_url: e.url,
    llm_keyless_local: e.local,
    api_key: e.local ? "" : e.secret.trim(),
    ...(reusable(e) ? { saved_id: e.id } : {}),
  };
}
function name(e: Entry) {
  const k = preset(e.url);
  const label =
    k === "Custom"
      ? e.url || k
      : k === "ChatGPT"
        ? "ChatGPT direct"
        : k === "Codex · Device code"
          ? "ChatGPT via Codex"
          : k;
  return e.id.slice(1) + " · " + label;
}
function ProviderPanel({
  item,
  entries,
  update,
  remove,
  allow,
  lock,
}: {
  item: Entry;
  entries: Entry[];
  update: (changes: Partial<Entry>) => void;
  remove: () => void;
  allow: (v: boolean) => void;
  lock: () => void;
}) {
  const { url, local, secret: key, looking, registration } = item;
  const [provider, setProvider] = useState(preset(url));
  const plan = !!registration;
  const Login = url === "codex" ? Device : ChatGPT;
  const go = isGo(url);
  const canList = usable(item);
  const freeRegistration = (value: string) =>
    slots.find(
      (slot) =>
        !entries.some(
          (other) =>
            other.id !== item.id &&
            other.url === value &&
            other.registration === slot,
        ),
    );
  const [notice, notify] = useState("");
  const [ready, setReady] = useState(true);
  const [refresh, reload] = useState(0);
  const pasted = useRef(false);
  const active = useRef<AbortController | null>(null);
  function clearList() {
    active.current?.abort();
    update({ catalog: [], looking: false });
    notify("");
    allow(false);
  }
  function changeUrl(value: string, complete = false) {
    clearList();
    setReady(complete);
    update({
      url: value,
      secret: "",
      connected: false,
      manual: new Map(),
      registration:
        value === "codex" || value === "chatgpt"
          ? freeRegistration(value)
          : undefined,
    });
  }

  // Only a completed paste, blur, saved connection or explicit refresh starts a lookup.
  useEffect(() => {
    if (!ready || !canList) return;
    const request = new AbortController();
    active.current = request;
    update({ looking: true });
    notify("");
    allow(false);
    const timer = setTimeout(async () => {
      try {
        const result = await api<{
          models: Model[];
          go_usage?: Record<string, number>;
        }>("/connection/models", fields(item), "POST", request.signal);
        if (request.signal.aborted) return;
        update({ catalog: result.models });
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
        update({ catalog: [] });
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
        if (!request.signal.aborted) update({ looking: false });
      }
    }, 0);
    return () => {
      clearTimeout(timer);
      request.abort();
    };
  }, [ready, canList, url, local, key, refresh, registration]);

  return (
    <section className="stack inset">
      <div className="spread">
        <strong>{name(item)}</strong>
        {entries.length > 1 && !item.connected && (
          <button className="secondary" type="button" onClick={remove}>
            Remove connection
          </button>
        )}
      </div>
      <div className="columns">
        <label>
          Provider
          <select
            disabled={item.connected}
            value={provider}
            onChange={(e) => {
              const k = e.target.value as keyof typeof presets;
              setProvider(k);
              changeUrl(presets[k], true);
              update({ local: k === "Local" });
            }}
          >
            {Object.keys(presets).map((k) => (
              <option
                key={k}
                value={k}
                disabled={
                  (k === "ChatGPT" || k === "Codex · Device code") &&
                  !freeRegistration(presets[k])
                }
              >
                {providerLabels[k] ?? k}
              </option>
            ))}
          </select>
        </label>
        {!plan && (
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
        )}
      </div>
      {plan ? (
        <Login
          slot={registration}
          lock={lock}
          change={(value) => {
            clearList();
            update({ connected: value });
            if (value && item.connected) reload((v) => v + 1);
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
                update({
                  local: e.target.checked,
                  secret: "",
                  manual: new Map(),
                });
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
                  update({ secret: e.target.value });
                  setReady(
                    pasted.current ||
                      (e.nativeEvent as InputEvent).inputType ===
                        "insertFromPaste",
                  );
                  pasted.current = false;
                }}
                onBlur={() => setReady(true)}
                required={!reusable(item)}
                placeholder={
                  reusable(item)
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
      {plan && item.connected && (
        <small>Signed in · Available to both models</small>
      )}
    </section>
  );
}

function initialEntries(initial: ConnectionInfo) {
  const providers = Object.entries(initial.providers ?? {});
  if (providers.length) return providers.map(([id, info]) => entry(id, info));
  return [entry("p1", initial)];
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
  const [entries, setEntries] = useState(() => initialEntries(initial));
  const nextId = useRef(
    Math.max(...entries.map((e) => Number(e.id.slice(1)))) + 1,
  );
  const [assigned, assign] = useState(() =>
    Object.fromEntries(
      slots.map((slot) => {
        const prior = initial[`${slot}_id`];
        return [slot, entries.find((e) => e.id === prior)?.id ?? entries[0].id];
      }),
    ),
  );
  const [choices, choose] = useState<Record<string, Selection>>(() => {
    const result: Record<string, Selection> = {};
    for (const slot of slots) {
      const id = assigned[slot];
      const saved = initial[`${slot}_id`];
      if (!saved || saved === id)
        result[slot + id] = {
          id: initial[`llm_${slot}_model`],
          mode: initial[`llm_${slot}_thinking`] ?? "default",
        };
    }
    return result;
  });
  function selected(slot: Slot) {
    return entries.find((e) => e.id === assigned[slot])!;
  }
  function selection(slot: Slot) {
    return choices[slot + assigned[slot]] ?? { id: "", mode: "default" };
  }
  const blocked = slots.some((slot) => {
    const e = selected(slot),
      value = selection(slot);
    return (
      e.looking ||
      !usable(e) ||
      (value.mode !== "default" &&
        !e.catalog.find((m) => m.id === value.id)?.modes.includes(value.mode))
    );
  });
  function update(item: Entry, changes: Partial<Entry>) {
    if (
      (changes.url !== undefined && changes.url !== item.url) ||
      (changes.local !== undefined && changes.local !== item.local)
    ) {
      choose((old) => {
        const copy = { ...old };
        for (const slot of slots) delete copy[slot + item.id];
        return copy;
      });
    }
    setEntries((old) =>
      old.map((e) => (e.id === item.id ? { ...e, ...changes } : e)),
    );
  }
  function remove(item: Entry) {
    allow(false);
    const remaining = entries.filter((e) => e.id !== item.id);
    setEntries(remaining);
    assign((old) =>
      Object.fromEntries(
        slots.map((slot) => [
          slot,
          old[slot] === item.id ? remaining[0].id : old[slot],
        ]),
      ),
    );
  }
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
    const rate = (s: string) => ({
      input_per_1m: f[s + "In"] ?? "0",
      output_per_1m: f[s + "Out"] ?? "0",
    });
    busy(true);
    setError("");
    try {
      await api("/connection", {
        providers: Object.fromEntries(
          entries.filter(usable).map((e) => [e.id, fields(e)]),
        ),
        fast_id: assigned.fast,
        deep_id: assigned.deep,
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
          Connect each provider once, then choose a provider and model for each
          task.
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
            <div className="spread">
              <h2>Connect your providers</h2>
              <button
                type="button"
                className="secondary"
                disabled={entries.length >= 32}
                onClick={() => {
                  allow(false);
                  const added = entry("p" + nextId.current++);
                  setEntries((old) => [...old, added]);
                }}
              >
                Add provider
              </button>
            </div>
            <small>
              Sign-ins and logouts take effect immediately. Test &amp; save
              stores API keys and assignments. Only the selected models are
              tested. Disconnect a signed-in account before removing it.
            </small>
            {entries.map((item) => (
              <ProviderPanel
                key={item.id}
                item={item}
                entries={entries}
                update={(changes) => update(item, changes)}
                remove={() => remove(item)}
                allow={allow}
                lock={lock}
              />
            ))}
            <h2>Choose your models</h2>
            <div className="columns">
              {slots.map((slot) => {
                const item = selected(slot),
                  value = selection(slot);
                const found = item.catalog.find((m) => m.id === value.id);
                const prior = slots.find(
                  (s) =>
                    (initial[`${s}_id`] ?? "p1") === item.id &&
                    initial[`llm_${s}_model`] === value.id &&
                    item.original?.llm_base_url === item.url,
                );
                const configured =
                  prior &&
                  !item.secret &&
                  initial[`${prior}_source`] === "Configured";
                const manual = item.manual.get(value.id);
                const rate =
                  manual ??
                  (configured ? initial[`${prior}_rate`] : found?.rate) ??
                  (prior
                    ? initial[`${prior}_rate`]
                    : { input_per_1m: "", output_per_1m: "" });
                const source = manual
                  ? "Manual"
                  : configured
                    ? "Configured"
                    : (found?.source ??
                      (prior
                        ? (initial[`${prior}_source`] ?? "Configured")
                        : null));
                return (
                  <div className="stack route" key={slot}>
                    <label>
                      {slot === "fast" ? "Fast provider" : "Deep provider"}
                      <select
                        value={item.id}
                        onChange={(event) => {
                          const id = event.target.value;
                          allow(false);
                          assign((old) => ({ ...old, [slot]: id }));
                        }}
                      >
                        {entries.map((e) => (
                          <option key={e.id} value={e.id} disabled={!usable(e)}>
                            {name(e)}
                          </option>
                        ))}
                      </select>
                    </label>
                    <ModelField
                      key={item.id + item.url}
                      slot={slot}
                      plan={!!item.registration || isGo(item.url)}
                      go={isGo(item.url)}
                      selection={value}
                      options={item.catalog}
                      rate={rate}
                      source={source}
                      change={(v) => {
                        allow(false);
                        choose((old) => ({ ...old, [slot + item.id]: v }));
                      }}
                      edit={(v) => {
                        allow(false);
                        update(item, {
                          manual: new Map(item.manual).set(value.id, v),
                        });
                      }}
                    />
                  </div>
                );
              })}
            </div>
            {slots.some(
              (slot) =>
                !selected(slot).registration && !isGo(selected(slot).url),
            ) && (
              <small>
                API rates are estimates. Reasoning can add output tokens. Enter
                zero only for free models.
              </small>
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

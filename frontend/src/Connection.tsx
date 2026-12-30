import { ErrorNotice } from "./ErrorNotice";
import { SettingToggle } from "./SettingToggle";
import {
  useEffect,
  useId,
  useLayoutEffect,
  useRef,
  useState,
  type ReactNode,
} from "react";
import {
  KeyRound,
  Plus,
  RefreshCw,
  ShieldCheck,
  SlidersHorizontal,
  Sparkles,
  Trash2,
  X,
  Zap,
} from "lucide-react";
import { Device } from "./Device";
import { limitValue, UsageLimit } from "./UsageLimit";
import { ChatGPT, ManageUsage } from "./ChatGPT";
import { api, ApiError } from "./api";
import {
  ModelField,
  type Model,
  type Rate,
  type Selection,
} from "./ModelField";
import {
  presets,
  presetForUrl,
  presetOrder,
  ProviderLogo,
  providerMeta,
  type PresetKey,
} from "./ProviderLogo";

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
  tested_ids?: string[];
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
  max_daily_tokens: number | null;
  max_daily_requests: number | null;
  daily_usd_cap: string | null;
  monthly_usd_cap: string | null;
}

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
  restoring: boolean;
  account?: string;
  looking: boolean;
  notice: string;
  catalog: Model[];
  manual: Map<string, Rate>;
  ready: boolean;
  refresh: number;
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
    restoring: !!info?.registration,
    connected: false,
    looking: false,
    notice: "",
    catalog: [],
    manual: new Map(),
    ready: true,
    refresh: 0,
  };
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

function needsCatalog(e: Entry) {
  return (e.registration || isGo(e.url)) && !e.catalog.length;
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

function providerTitle(e: Entry) {
  const k = presetForUrl(e.url);
  if (k === "Custom") {
    try {
      return e.url ? new URL(e.url).host : "Custom endpoint";
    } catch {
      return e.url || "Custom endpoint";
    }
  }
  return providerMeta[k].title;
}

function optionName(e: Entry) {
  const k = presetForUrl(e.url);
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

function providerSubtitle(e: Entry) {
  if (e.registration) {
    if (e.account) return e.account;
    return e.url === "codex"
      ? "Device code · ChatGPT plan"
      : "Browser callback · ChatGPT plan";
  }
  if (e.local) {
    try {
      return "Keyless local · " + new URL(e.url).host;
    } catch {
      return "Keyless local";
    }
  }
  try {
    return new URL(e.url).host;
  } catch {
    return e.url || "Endpoint required";
  }
}

function ModalDialog({
  title,
  subtitle,
  icon,
  onClose,
  wide,
  children,
}: {
  title: string;
  subtitle?: string;
  icon?: ReactNode;
  onClose: () => void;
  wide?: boolean;
  children: ReactNode;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  const titleId = useId();
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return;
    if (typeof el.showModal === "function") {
      if (!el.open) el.showModal();
    } else {
      el.setAttribute("open", "");
    }
    return () => {
      if (typeof el.close === "function") {
        if (el.open) el.close();
      } else {
        el.removeAttribute("open");
      }
    };
  }, []);
  return (
    <dialog
      ref={ref}
      className={"card provider-dialog" + (wide ? " provider-dialog-wide" : "")}
      aria-labelledby={titleId}
      onCancel={(e) => {
        e.preventDefault();
        onClose();
      }}
      onClick={(e) => {
        if (e.target === ref.current) onClose();
      }}
    >
      <div className="provider-dialog-header">
        <div className="row">
          {icon}
          <div>
            <h2 id={titleId}>{title}</h2>
            {subtitle && <small>{subtitle}</small>}
          </div>
        </div>
        <button
          type="button"
          className="ghost icon-btn"
          aria-label="Close"
          onClick={onClose}
        >
          <X size={18} />
        </button>
      </div>
      <div className="provider-dialog-body stack">{children}</div>
    </dialog>
  );
}

function ProviderSync({
  item,
  dialogOpen,
  update,
  allow,
  lock,
}: {
  item: Entry;
  dialogOpen: boolean;
  update: (changes: Partial<Entry>) => void;
  allow: (v: boolean) => void;
  lock: () => void;
}) {
  const {
    url,
    local,
    secret: key,
    registration,
    restoring,
    ready,
    refresh,
  } = item;
  const plan = !!registration;
  const go = isGo(url);
  const canList = usable(item);

  // The open dialog checks sign-in itself.
  useEffect(() => {
    if (!registration || dialogOpen || !restoring) return;
    let cancelled = false;
    const path =
      (url === "codex" ? "/connection/device/" : "/connection/chatgpt/") +
      registration;
    void api<{ connected: boolean; pending?: boolean; account?: string }>(path)
      .then((res) => {
        if (cancelled) return;
        update({
          restoring: false,
          connected: res.connected && !res.pending,
          account: res.account,
        });
      })
      .catch((e) => {
        if (cancelled) return;
        if (e instanceof ApiError && e.status === 401) lock();
        else update({ restoring: false });
      });
    return () => {
      cancelled = true;
    };
  }, [registration, url, dialogOpen, restoring]);

  // Mark the catalog as loading before the selectors can paint with empty options.
  useLayoutEffect(() => {
    if (!ready || !canList) return;
    const request = new AbortController();
    update({ looking: true, notice: "" });
    allow(false);
    const timer = setTimeout(async () => {
      try {
        const result = await api<{
          models: Model[];
          go_usage?: Record<string, number>;
        }>("/connection/models", fields(item), "POST", request.signal);
        if (request.signal.aborted) return;
        update({
          catalog: result.models,
          notice:
            result.models.length +
            (result.models.length === 1 ? " model" : " models") +
            (plan || go ? " available." : " available. Search by ID below.") +
            (result.go_usage
              ? " Go usage · " +
                Object.entries(result.go_usage)
                  .map(([k, v]) => k + " " + v + "%")
                  .join(", ")
              : ""),
        });
        allow(false);
      } catch (e) {
        if (request.signal.aborted) return;
        if (e instanceof ApiError && e.status === 401) {
          lock();
          return;
        }
        update({
          catalog: [],
          notice:
            e instanceof ApiError
              ? e.message
              : go
                ? "Cannot load Go models. Check your subscription and refresh."
                : plan
                  ? "Cannot load ChatGPT models. Try refreshing."
                  : "Cannot load models. Enter model IDs and rates manually.",
        });
      } finally {
        if (!request.signal.aborted) update({ looking: false });
      }
    }, 0);
    return () => {
      clearTimeout(timer);
      request.abort();
    };
  }, [ready, canList, url, local, key, refresh, registration]);

  return null;
}

function AddProviderDialog({
  entries,
  onSelect,
  onClose,
}: {
  entries: Entry[];
  onSelect: (presetKey: PresetKey, registration?: Slot) => void;
  onClose: () => void;
}) {
  const freeRegistration = (value: string) =>
    slots.find(
      (slot) =>
        !entries.some(
          (other) => other.url === value && other.registration === slot,
        ),
    );
  return (
    <ModalDialog
      title="Add a provider"
      subtitle="Choose an AI provider to connect to Shortlist."
      onClose={onClose}
      wide
    >
      <div className="provider-picker-grid">
        {presetOrder.map((k) => {
          const meta = providerMeta[k];
          const url = presets[k];
          const isPlan = url === "codex" || url === "chatgpt";
          const slot = isPlan ? freeRegistration(url) : undefined;
          const disabled = isPlan && !slot;
          return (
            <button
              key={k}
              type="button"
              className="provider-pick-card"
              disabled={disabled}
              onClick={() => onSelect(k, slot)}
            >
              <ProviderLogo preset={k} size={22} />
              <div className="provider-pick-copy">
                <strong>{meta.title}</strong>
                <small>{disabled ? "Slot limit reached" : meta.subtitle}</small>
              </div>
            </button>
          );
        })}
      </div>
    </ModalDialog>
  );
}

function ProviderConfigDialog({
  item,
  entries,
  update,
  remove,
  allow,
  lock,
  onClose,
}: {
  item: Entry;
  entries: Entry[];
  update: (changes: Partial<Entry>) => void;
  remove: () => void;
  allow: (v: boolean) => void;
  lock: () => void;
  onClose: () => void;
}) {
  const { url, local, secret: key, looking, registration, notice } = item;
  const [provider, setProvider] = useState<PresetKey>(() => presetForUrl(url));
  const plan = !!registration;
  const Login = url === "codex" ? Device : ChatGPT;
  const go = isGo(url);
  const canList = usable(item);
  const pasted = useRef(false);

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

  function changeUrl(value: string, complete = false, nextLocal?: boolean) {
    allow(false);
    update({
      url: value,
      ...(nextLocal !== undefined ? { local: nextLocal } : {}),
      secret: "",
      connected: false,
      restoring: false,
      account: undefined,
      catalog: [],
      looking: false,
      notice: "",
      manual: new Map(),
      ready: complete,
      registration:
        value === "codex" || value === "chatgpt"
          ? freeRegistration(value)
          : undefined,
    });
  }

  const currentPreset = presetForUrl(url);

  return (
    <ModalDialog
      title={providerTitle(item)}
      subtitle={
        plan
          ? "Sign-ins and logouts take effect immediately."
          : "Configure credentials and test model discovery."
      }
      icon={<ProviderLogo preset={currentPreset} size={22} />}
      onClose={onClose}
      wide
    >
      <div className="columns">
        <label>
          Provider
          <select
            disabled={item.connected}
            value={provider}
            onChange={(e) => {
              const k = e.target.value as PresetKey;
              setProvider(k);
              changeUrl(presets[k], true, k === "Local");
            }}
          >
            {presetOrder.map((k) => (
              <option
                key={k}
                value={k}
                disabled={
                  (k === "ChatGPT" || k === "Codex · Device code") &&
                  !freeRegistration(presets[k])
                }
              >
                {providerMeta[k].optionLabel}
              </option>
            ))}
          </select>
        </label>
        {!plan && (
          <label>
            API base URL
            <input
              type="url"
              onBlur={() => update({ ready: true })}
              placeholder="https://provider.example/v1"
              value={url}
              required
              onChange={(e) => {
                setProvider("Custom");
                changeUrl(e.target.value, false);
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
            if (item.restoring || value !== item.connected) {
              allow(false);
              update({
                restoring: false,
                connected: value,
                catalog: [],
                looking: false,
                notice: "",
                ready: true,
              });
            }
          }}
        />
      ) : (
        <>
          {go && (
            <div className="warning">
              Turn off <strong>Use balance</strong> in OpenCode before testing
              to prevent pay-as-you-go charges. Shortlist tracks Go requests and
              tokens; USD caps cannot cover provider overages.
            </div>
          )}
          {provider === "OpenCode Console" && (
            <div className="info">
              Console bills API usage separately. Choose OpenCode Go to use your
              subscription.
            </div>
          )}
          {provider === "Claude" && (
            <div className="info">
              Use an Anthropic API key. API usage is billed separately from a
              Claude subscription.
            </div>
          )}
          <SettingToggle
            title="Keyless local service"
            description="Use a private address reachable from the API container. Shortlist sends no API key or custom headers in this mode."
            checked={local}
            onChange={(e) => {
              allow(false);
              update({
                local: e.target.checked,
                secret: "",
                catalog: [],
                looking: false,
                notice: "",
                manual: new Map(),
                ready: true,
              });
            }}
          />
          {!local && (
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
                  allow(false);
                  const fromPaste =
                    pasted.current ||
                    (e.nativeEvent as InputEvent).inputType ===
                      "insertFromPaste";
                  pasted.current = false;
                  update({
                    secret: e.target.value,
                    catalog: [],
                    looking: false,
                    notice: "",
                    ready: fromPaste,
                  });
                }}
                onBlur={() => update({ ready: true })}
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

      <div className="inset spread provider-status-bar">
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
          onClick={() => update({ ready: true, refresh: item.refresh + 1 })}
        >
          <RefreshCw size={15} />
          Refresh models
        </button>
      </div>

      <div className="spread provider-dialog-footer">
        <div>
          {entries.length > 1 && !item.connected && (
            <button
              className="secondary danger-text"
              type="button"
              onClick={() => {
                remove();
                onClose();
              }}
            >
              <Trash2 size={15} />
              Remove provider
            </button>
          )}
        </div>
        <button type="button" onClick={onClose}>
          Done
        </button>
      </div>
    </ModalDialog>
  );
}

function initialEntries(initial: ConnectionInfo) {
  const providers = Object.entries(initial.providers ?? {});
  if (providers.length) return providers.map(([id, info]) => entry(id, info));
  return [entry("p1", initial)];
}

export function Connection({
  applications,
  browse,
  experience,
  initial,
  done,
  cancel,
  lock,
}: {
  applications?: () => void;
  browse?: () => void;
  experience?: () => void;
  initial: ConnectionInfo;
  done: () => void;
  cancel?: () => void;
  lock: () => void;
}) {
  const [entries, setEntries] = useState(() => initialEntries(initial));
  const nextId = useRef(
    Math.max(...entries.map((e) => Number(e.id.slice(1)))) + 1,
  );
  const [adding, setAdding] = useState(false);
  const [editingId, setEditingId] = useState<string | null>(null);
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
    return entries.find((e) => e.id === assigned[slot]) ?? entries[0];
  }
  function selection(slot: Slot) {
    return choices[slot + assigned[slot]] ?? { id: "", mode: "default" };
  }

  const needsTest = slots.some((slot) => {
    const e = selected(slot);
    const known = initial.tested_ids ?? [
      initial.fast_id ?? "p1",
      initial.deep_id ?? "p1",
    ];
    return (
      !initial.ready ||
      !known.includes(e.id) ||
      !e.original ||
      !!e.secret.trim() ||
      e.local !== e.original.llm_keyless_local ||
      e.url !== entry(e.id, e.original).url ||
      e.registration !== (e.original.registration ?? undefined)
    );
  });
  const loading = entries.some((e) => e.restoring || e.looking);
  const visibleSlots = loading ? [] : slots;
  const blocked =
    loading ||
    slots.some((slot) => {
      const e = selected(slot),
        value = selection(slot);
      return (
        !usable(e) ||
        needsCatalog(e) ||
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
    // Only fill empty slots during setup. Background checks never change routes.
    if (
      !initial.ready &&
      editingId === item.id &&
      !usable(item) &&
      usable({ ...item, ...changes })
    ) {
      for (const slot of slots) {
        if (!initial.providers?.[assigned[slot]] && !usable(selected(slot)))
          assign((old) => ({ ...old, [slot]: item.id }));
      }
    }
  }

  function remove(item: Entry) {
    allow(false);
    const remaining = entries.filter((e) => e.id !== item.id);
    setEntries(remaining);
    if (editingId === item.id) setEditingId(null);
    assign((old) =>
      Object.fromEntries(
        slots.map((slot) => [
          slot,
          old[slot] === item.id ? remaining[0].id : old[slot],
        ]),
      ),
    );
  }

  function handleAddProvider(presetKey: PresetKey, registration?: Slot) {
    allow(false);
    const id = "p" + nextId.current++;
    const url = presets[presetKey];
    const added: Entry = {
      ...entry(id),
      url,
      local: presetKey === "Local",
      registration,
      ready: presetKey === "Local",
    };
    setEntries((old) => [...old, added]);
    setAdding(false);
    setEditingId(id);
  }

  const [consent, allow] = useState(false),
    [error, setError] = useState(""),
    [testing, busy] = useState(false);
  const [requests, setRequests] = useState(
    initial.max_daily_requests?.toString() ?? null,
  );
  const zeroRequests = requests !== null && Number(requests) === 0;
  async function connect(form: HTMLFormElement) {
    const data = new FormData(form);
    const f = Object.fromEntries(data);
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
        max_daily_requests: limitValue(data, "max_daily_requests"),
        max_daily_tokens: limitValue(data, "max_daily_tokens"),
        daily_usd_cap: limitValue(data, "daily_usd_cap"),
        monthly_usd_cap: limitValue(data, "monthly_usd_cap"),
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

  const editingEntry = editingId
    ? entries.find((e) => e.id === editingId)
    : undefined;

  return (
    <main className="setup stack">
      {entries.map((item) => (
        <ProviderSync
          key={item.id}
          item={item}
          dialogOpen={editingId === item.id}
          update={(changes) => update(item, changes)}
          allow={allow}
          lock={lock}
        />
      ))}

      <div className="title">
        <ShieldCheck />
        Shortlist · Private workspace
      </div>

      <section className="card stack">
        <div className="setup-header">
          <h1>{cancel ? "Model connection" : "Connect your models"}</h1>
          <p>
            Add your AI providers, then pick a Fast and Deep model for your
            workspace.
          </p>
        </div>
        {initial.problem && <ErrorNotice message={initial.problem} />}
        {experience && (
          <button className="secondary" type="button" onClick={experience}>
            Open Experience without a provider
          </button>
        )}
        {applications && (
          <button className="secondary" type="button" onClick={applications}>
            Open applications without a provider
          </button>
        )}
        {browse && (
          <button className="secondary" type="button" onClick={browse}>
            Browse stored jobs and reports
          </button>
        )}

        <form
          onSubmit={(e) => {
            e.preventDefault();
            if ((!needsTest || consent) && !testing && !blocked)
              void connect(e.currentTarget);
          }}
          onChange={(e) => {
            if (e.target.getAttribute("name") !== "consent") allow(false);
          }}
        >
          <fieldset className="stack" disabled={testing}>
            <div className="stack setup-section">
              <p className="info">
                Configure a provider, then assign your Fast and Deep models. One
                provider can handle both. Save below to apply model and limit
                changes.
              </p>
              <div className="spread">
                <div>
                  <h2>Providers</h2>
                  <small>
                    Click a provider to configure keys, sign in, or refresh its
                    model list.
                  </small>
                </div>
                <button
                  type="button"
                  className="secondary"
                  disabled={entries.length >= 32}
                  onClick={() => setAdding(true)}
                >
                  <Plus size={16} />
                  Add provider
                </button>
              </div>

              <div className="provider-list">
                {entries.map((item) => {
                  const k = presetForUrl(item.url);
                  const isReady = usable(item);
                  const pending = item.restoring || item.looking;
                  const usedBy: string[] = [];
                  if (assigned.fast === item.id) usedBy.push("Fast");
                  if (assigned.deep === item.id) usedBy.push("Deep");
                  return (
                    <div
                      key={item.id}
                      className={"provider-card" + (isReady ? " is-ready" : "")}
                    >
                      <div className="provider-card-main">
                        <ProviderLogo preset={k} size={22} />
                        <div className="provider-card-copy">
                          <div className="provider-card-title">
                            <strong>{providerTitle(item)}</strong>
                            <span
                              className={
                                "status-pill " +
                                (pending
                                  ? "status-loading"
                                  : isReady
                                    ? "status-ready"
                                    : "status-pending")
                              }
                            >
                              {pending
                                ? "Loading…"
                                : isReady
                                  ? item.catalog.length > 0
                                    ? `${item.catalog.length} ${item.catalog.length === 1 ? "model" : "models"}`
                                    : item.connected
                                      ? "Connected"
                                      : "Ready"
                                  : "Setup needed"}
                            </span>
                            {usedBy.map((slot) => (
                              <span key={slot} className="slot-chip">
                                {slot}
                              </span>
                            ))}
                          </div>
                          <small className="provider-card-sub">
                            {providerSubtitle(item)}
                            {item.notice && item.notice.includes("Go usage")
                              ? " · " +
                                item.notice.slice(
                                  item.notice.indexOf("Go usage"),
                                )
                              : ""}
                          </small>
                        </div>
                      </div>
                      <div className="provider-card-actions">
                        <button
                          type="button"
                          className="secondary"
                          aria-label={`Configure ${providerTitle(item)}`}
                          onClick={() => setEditingId(item.id)}
                        >
                          <SlidersHorizontal size={15} />
                          Configure
                        </button>
                        {entries.length > 1 && !item.connected && (
                          <button
                            type="button"
                            className="secondary danger-text icon-btn"
                            aria-label={`Remove ${providerTitle(item)}`}
                            onClick={() => remove(item)}
                          >
                            <Trash2 size={16} />
                          </button>
                        )}
                      </div>
                    </div>
                  );
                })}
              </div>
            </div>

            <div className="stack setup-section">
              <div>
                <h2>Models</h2>
                <small>
                  Assign a Fast model for job postings and a Deep model for
                  resume extraction and tailoring.
                </small>
              </div>
              {loading && (
                <p role="status">Checking connections and loading models…</p>
              )}
              <div className="columns" hidden={loading}>
                {visibleSlots.map((slot) => {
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
                    <div className="stack route model-slot" key={slot}>
                      <div className="model-slot-header">
                        <span className="model-slot-icon">
                          {slot === "fast" ? (
                            <Zap size={16} />
                          ) : (
                            <Sparkles size={16} />
                          )}
                        </span>
                        <div>
                          <strong>
                            {slot === "fast" ? "Fast model" : "Deep model"}
                          </strong>
                          <small>
                            {slot === "fast"
                              ? "Job extraction and discovery"
                              : "Experience extraction and resume tailoring"}
                          </small>
                        </div>
                      </div>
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
                            <option
                              key={e.id}
                              value={e.id}
                              disabled={!usable(e)}
                            >
                              {optionName(e)}
                            </option>
                          ))}
                        </select>
                      </label>
                      {needsCatalog(item) ? (
                        <p>
                          Configure {providerTitle(item)} to connect and load
                          models, or choose another provider.
                        </p>
                      ) : (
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
                      )}
                    </div>
                  );
                })}
              </div>
              {visibleSlots.some(
                (slot) =>
                  !selected(slot).registration && !isGo(selected(slot).url),
              ) && (
                <small>
                  API rates are estimates. Reasoning can add output tokens.
                  Enter zero only for free models.
                </small>
              )}
            </div>

            <div className="stack setup-section">
              <div className="setting-heading">
                <h2>Usage limits</h2>
                <small>
                  Workspace limits apply across providers. Unlimited usage can
                  incur charges.
                </small>
              </div>
              <h3>Daily requests and tokens</h3>
              <div className="columns">
                <UsageLimit
                  label={limits.max_daily_requests}
                  name="max_daily_requests"
                  initial={initial.max_daily_requests}
                  value={requests}
                  onChange={setRequests}
                />
                <UsageLimit
                  name="max_daily_tokens"
                  label={limits.max_daily_tokens}
                  initial={initial.max_daily_tokens}
                />
              </div>
              {zeroRequests && (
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
              <h3>Spending limits</h3>
              <div className="columns">
                {(["daily_usd_cap", "monthly_usd_cap"] as const).map((k) => (
                  <UsageLimit
                    key={k}
                    name={k}
                    label={limits[k]}
                    initial={initial[k]}
                    step="any"
                  />
                ))}
              </div>
              <small>
                {zeroRequests && "Your daily request cap is zero. "}
                Choose a positive limit or Unlimited for each cap.{" "}
                {needsTest
                  ? "Connection tests use a short JSON request and count against these limits."
                  : "Saving these changes uses no model tokens."}
              </small>
            </div>

            <div className="setting-group">
              <p>
                Changing the Deep provider, model or thinking setting can
                trigger a paid master résumé refresh if automatic updates are
                on. That sends all résumé-approved experience and skills from
                your selected sources to the selected Deep provider. With
                updates off, the next manual refresh or resume build uses the
                new settings.
              </p>
              {needsTest && (
                <label className="check">
                  <input
                    type="checkbox"
                    name="consent"
                    checked={consent}
                    onChange={(e) => allow(e.target.checked)}
                  />
                  I agree to test each selected model and thinking combination
                  on new or changed connections before saving.
                </label>
              )}

              {error && (
                <ErrorNotice message={error}>
                  {error.includes("ChatGPT") && <ManageUsage />}
                </ErrorNotice>
              )}

              <div className="end">
                {cancel && (
                  <button className="ghost" type="button" onClick={cancel}>
                    Cancel
                  </button>
                )}
                <button
                  disabled={blocked || (needsTest && !consent) || zeroRequests}
                >
                  {needsTest
                    ? testing
                      ? "Testing connection…"
                      : "Test & save"
                    : testing
                      ? "Saving…"
                      : "Save changes"}
                </button>
              </div>
            </div>
          </fieldset>
        </form>
      </section>

      {adding && (
        <AddProviderDialog
          entries={entries}
          onSelect={handleAddProvider}
          onClose={() => setAdding(false)}
        />
      )}

      {editingEntry && (
        <ProviderConfigDialog
          key={editingEntry.id}
          item={editingEntry}
          entries={entries}
          update={(changes) => update(editingEntry, changes)}
          remove={() => remove(editingEntry)}
          allow={allow}
          lock={lock}
          onClose={() => setEditingId(null)}
        />
      )}
    </main>
  );
}

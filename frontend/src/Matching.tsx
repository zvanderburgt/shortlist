import { useState } from "react";
import { api, Run } from "./api";

type Mode = "off" | "local" | "cloud";
type SavedConnection = {
  id: string;
  provider: string;
  slots: string[];
};
type Config = {
  mode: Mode;
  provider?: string;
  model?: string;
  price?: number;
  dimensions?: number;
  approved_hash?: string;
  saved_id?: string;
};
type Preview = {
  config: Config;
  preview: string;
  sample: string | null;
  hash: string;
  endpoints: Record<string, string>;
  go_rates: Record<string, number>;
  connections?: SavedConnection[];
};
const labels = {
  off: "Off · rules only",
  local: "Local · CPU",
  cloud: "Cloud · API embeddings",
};
const providerNames: Record<string, string> = {
  go: "OpenCode Go",
  openai: "OpenAI API",
  openrouter: "OpenRouter",
};

function connectionLabel(item: SavedConnection) {
  const name = providerNames[item.provider] ?? item.provider;
  const role = item.slots.length
    ? item.slots.map((s) => s[0].toUpperCase() + s.slice(1)).join(" & ")
    : item.id;
  return `Use saved ${name} connection (${role})`;
}

function defaultCredential(
  nextProvider: string,
  config: Config,
  connections: SavedConnection[],
) {
  const matching = connections.filter((c) => c.provider === nextProvider);
  if (config.mode === "cloud" && config.provider === nextProvider) {
    if (config.saved_id) {
      return matching.some((c) => c.id === config.saved_id)
        ? config.saved_id
        : (matching[0]?.id ?? "");
    }
    return "";
  }
  return matching[0]?.id ?? "";
}

export function Matching({ run }: { run: Run }) {
  const [data, set] = useState<Preview>();
  const [mode, choose] = useState<Mode>("off");
  const [provider, select] = useState("openai");
  const [credential, selectCredential] = useState("");
  const [goModel, selectGo] = useState("text-embedding-3-small");
  const [message, notify] = useState("");
  const [error, fail] = useState(false);
  async function load() {
    fail(false);
    notify("");
    try {
      const result = await api<Preview>("/sources/matching");
      const conns = result.connections ?? [];
      const nextProvider =
        result.config.mode === "cloud"
          ? result.config.provider!
          : (conns[0]?.provider ?? "openai");
      set(result);
      choose(result.config.mode);
      if (result.config.provider === "go") selectGo(result.config.model!);
      select(nextProvider);
      selectCredential(defaultCredential(nextProvider, result.config, conns));
    } catch {
      fail(true);
    }
  }
  const connections = data?.connections ?? [];
  const matchingConnections = connections.filter(
    (c) => c.provider === provider,
  );
  const usingSaved =
    credential !== "" && matchingConnections.some((c) => c.id === credential);
  const missingSaved =
    data?.config.mode === "cloud" &&
    Boolean(data.config.saved_id) &&
    !connections.some(
      (c) =>
        c.id === data.config.saved_id && c.provider === data.config.provider,
    );
  return (
    <details
      className="inset"
      onToggle={(e) => {
        if (e.currentTarget.open) void load();
        else set(undefined);
      }}
    >
      <summary>Semantic matching</summary>
      {error ? (
        <button onClick={load}>Retry loading settings</button>
      ) : !data ? (
        <p>Loading settings…</p>
      ) : (
        <form
          className="stack"
          onSubmit={(e) => {
            e.preventDefault();
            const form = e.currentTarget,
              fields = new FormData(form);
            run("Saving semantic matching", async () => {
              const config = await api<Config>(
                "/sources/matching",
                mode === "cloud"
                  ? {
                      mode,
                      provider,
                      model: fields.get("model"),
                      ...(usingSaved
                        ? { saved_id: credential }
                        : { key: fields.get("key") }),
                      price: Number(fields.get("price")),
                      consent: fields.has("consent"),
                      approved_hash: data.hash,
                    }
                  : { mode },
                "PUT",
              );
              set({ ...data, config });
              const key =
                form.querySelector<HTMLInputElement>('input[name="key"]');
              if (key) key.value = "";
              const consent = form.querySelector<HTMLInputElement>(
                'input[name="consent"]',
              );
              if (consent) consent.checked = false;
              notify(
                "Saved. Choose Rank existing jobs or wait for the next discovery run.",
              );
            });
          }}
        >
          <p>
            Current setting · {labels[data.config.mode]}{" "}
            {data.config.mode === "cloud" &&
              " · " +
                data.config.model +
                " · " +
                data.config.dimensions +
                " dimensions"}
          </p>
          {data.config.mode === "cloud" &&
            data.config.approved_hash !== data.hash && (
              <p className="warning">
                Your profile changed. Cloud matching is paused until you approve
                it again.
              </p>
            )}
          {missingSaved && (
            <p className="warning">
              The saved connection used for cloud matching is no longer
              available. Choose another connection or enter an API key.
            </p>
          )}
          <label>
            Semantic matching mode
            <select
              value={mode}
              onChange={(e) => {
                choose(e.target.value as Mode);
                notify("");
              }}
            >
              {Object.entries(labels).map(([key, name]) => (
                <option value={key} key={key}>
                  {name}
                </option>
              ))}
            </select>
          </label>
          <p>
            Rules rank the inbox using your preferences and confirmed
            experience. Local and Cloud compare up to 32 eligible jobs per run.
            Fast and Deep are separate.
          </p>
          {mode === "local" && (
            <p>
              The worker downloads Potion Base 2M from Hugging Face once (about
              8 MB). Profile and posting text stay on your server.
            </p>
          )}
          {mode !== "cloud" &&
            data.config.mode === "cloud" &&
            !data.config.saved_id && (
              <p>Saving this setting removes the stored embedding key.</p>
            )}
          {mode === "cloud" && (
            <>
              <label>
                Embedding provider
                <select
                  value={provider}
                  onChange={(e) => {
                    const next = e.target.value;
                    select(next);
                    selectCredential(
                      defaultCredential(next, data.config, connections),
                    );
                  }}
                >
                  <option value="go">OpenCode Go</option>
                  <option value="openai">OpenAI API</option>
                  <option value="openrouter">OpenRouter</option>
                </select>
              </label>
              <small>{data.endpoints[provider]}</small>
              <div key={provider} className="stack">
                <div className="columns">
                  <label>
                    Embedding model
                    {provider === "go" ? (
                      <select
                        name="model"
                        value={goModel}
                        onChange={(e) => selectGo(e.target.value)}
                      >
                        {Object.keys(data.go_rates).map((model) => (
                          <option key={model}>{model}</option>
                        ))}
                      </select>
                    ) : (
                      <input
                        required
                        name="model"
                        maxLength={128}
                        defaultValue={
                          data.config.provider === provider
                            ? data.config.model
                            : provider === "openai"
                              ? "text-embedding-3-small"
                              : "openai/text-embedding-3-small"
                        }
                      />
                    )}
                  </label>
                  <label>
                    Input USD per million tokens
                    {provider === "go" ? (
                      <input
                        name="price"
                        readOnly
                        value={data.go_rates[goModel]}
                      />
                    ) : (
                      <input
                        required
                        type="number"
                        min="0.000001"
                        step="any"
                        max="1000"
                        name="price"
                        defaultValue={
                          data.config.provider === provider
                            ? data.config.price
                            : undefined
                        }
                      />
                    )}
                  </label>
                </div>
                {matchingConnections.length > 0 && (
                  <label>
                    API credentials
                    <select
                      value={usingSaved ? credential : ""}
                      onChange={(e) => selectCredential(e.target.value)}
                    >
                      {matchingConnections.map((item) => (
                        <option value={item.id} key={item.id}>
                          {connectionLabel(item)}
                        </option>
                      ))}
                      <option value="">Enter a separate API key</option>
                    </select>
                  </label>
                )}
                {!usingSaved && (
                  <label>
                    Embedding API key
                    <input
                      required
                      name="key"
                      type="password"
                      autoComplete="off"
                      maxLength={8192}
                    />
                  </label>
                )}
                <p>
                  {usingSaved
                    ? "The test sends only “Shortlist connection test” using your saved connection. Tests and subsequent requests count toward your Ops limits at the displayed rate. Go rates estimate plan usage."
                    : "The test sends only “Shortlist connection test”. On success the key is encrypted and saved. Tests and subsequent requests count toward your Ops limits at the displayed rate. Go rates estimate plan usage."}
                </p>
                <strong>Profile text to send</strong>
                <p style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>
                  {data.preview ||
                    "Add a target role or confirm experience first."}
                </p>
                <p>
                  Only target and adjacent roles and confirmed details are
                  included, up to 3,200 characters. Check for personal details
                  before approving. Changes to this text pause cloud requests.
                </p>
                <details>
                  <summary>Example job text sent to the provider</summary>
                  <p>{data.sample || "No posting available yet."}</p>
                </details>
                <label className="check">
                  <input name="consent" type="checkbox" required />I approve
                  sending the profile above and up to 1,000 characters of each
                  selected job’s title and description to {provider} on manual
                  and scheduled runs.
                </label>
              </div>
            </>
          )}
          <div className="end">
            <button disabled={mode === "cloud" && !data.preview}>
              {mode === "cloud" ? "Test and enable Cloud" : "Save matching"}
            </button>
          </div>
          {message && <p role="status">{message}</p>}
        </form>
      )}
    </details>
  );
}

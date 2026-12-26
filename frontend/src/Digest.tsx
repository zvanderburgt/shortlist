import { ErrorNotice } from "./ErrorNotice";
import { SettingToggle } from "./SettingToggle";
import { useEffect, useState } from "react";
import { useUnsaved } from "./hooks/useUnsaved";
import { Trail } from "./Trail";
import { ArrowRight, ArrowUpRight, ChevronDown, RefreshCw } from "lucide-react";
import { api, cost, date, readable, Run } from "./api";

type Recommendation = {
  listing_id?: string;
  reason?: string;
  region_note?: string;
  possible_package?: boolean;
  title: string;
  company: string;
  url: string;
  fit: number | null;
  held?: boolean;
  provisional?: boolean;
  tier?: string;
  source: string;
  terms?: string[];
};

type Report = {
  start: string;
  end: string;
  matches: number;
  new: number;
  fetched: number;
  min_fit: number;
  gaps?: { skill: string; count: number }[];
  top: Recommendation[];
  watch?: Recommendation[];
  watch_count?: number;
  tokens: number;
  usd: number;
};
type Delivery = {
  date: string | null;
  created_at: string;
  status: string;
  error: string | null;
  retry_at: string | null;
  attempts: number;
};
const outcomes: Record<string, string> = {
  in_app: "In app only",
  empty: "Skipped empty email",
  sent: "Accepted by mail server",
  unknown: "Delivery uncertain · check your inbox",
  cancelled: "Cancelled after settings changed",
  authentication: "Check your SMTP login and app password",
  tls: "Secure connection failed",
  connection: "Unable to connect to SMTP",
  sender: "Sender refused",
  recipient: "Recipient refused",
  settings: "Check your saved email account",
  rejected: "Message rejected",
  interrupted: "Delivery interrupted",
};
function outcome(d: Delivery) {
  return [
    outcomes[d.status] ?? readable(d.status),
    d.error && outcomes[d.error],
    d.retry_at && "Retry " + date(d.retry_at),
  ]
    .filter(Boolean)
    .join(" · ");
}

function useDigest<T>(path: string) {
  const [data, set] = useState<T>(),
    [state, setState] = useState<"loading" | "ready" | "failed">("loading"),
    [failure, setFailure] = useState(""),
    [revision, refresh] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    setState("loading");
    api<T>("/digests" + path, undefined, "GET", controller.signal)
      .then((value) => {
        if (controller.signal.aborted) return;
        set(value);
        setState("ready");
      })
      .catch((error) => {
        if (controller.signal.aborted) return;
        setFailure(
          error instanceof Error
            ? error.message
            : "Check your connection and retry.",
        );
        setState("failed");
      });
    return () => controller.abort();
  }, [path, revision]);
  const name =
    path === "/history"
      ? "delivery history"
      : path === "/settings"
        ? "digest settings"
        : "digest";
  const reload =
    state === "loading" ? (
      <p role="status">
        {data ? "Updating" : "Loading"} {name}…
      </p>
    ) : (
      <>
        {state === "failed" && (
          <ErrorNotice
            message={failure}
            summary={`Couldn’t load ${name}.${data ? " Showing previous results." : ""}`}
          />
        )}
        <button
          type="button"
          className={
            path === "" && state === "ready"
              ? "secondary refresh-button"
              : "secondary"
          }
          title={state === "ready" ? `Refresh ${name}` : undefined}
          aria-label={state === "ready" ? `Refresh ${name}` : undefined}
          onClick={() => refresh((x) => x + 1)}
        >
          {state === "failed" ? (
            "Retry"
          ) : path === "" ? (
            <>
              <RefreshCw size={16} aria-hidden="true" />
              <span>Refresh digest</span>
            </>
          ) : (
            `Refresh ${name}`
          )}
        </button>
      </>
    );
  return { data, reload };
}

function Recommendations({
  items,
  openListing,
}: {
  items: Recommendation[];
  openListing?: (id: string) => void;
}) {
  return items.map((item) => (
    <div className="digest-match" key={item.listing_id ?? item.url}>
      {item.company && (
        <span className="company-initial" aria-hidden="true">
          {Array.from(item.company.trim())[0]}
        </span>
      )}
      <div className="spread">
        <h3>
          {item.listing_id && openListing ? (
            <a
              href={"/shortlist#listing=" + encodeURIComponent(item.listing_id)}
              onClick={(event) => {
                if (
                  event.metaKey ||
                  event.ctrlKey ||
                  event.shiftKey ||
                  event.altKey ||
                  event.button
                )
                  return;
                event.preventDefault();
                openListing(item.listing_id!);
              }}
            >
              {item.title} <ArrowRight size={16} aria-hidden="true" />
            </a>
          ) : (
            item.title
          )}
        </h3>
        {item.tier ? (
          <span className="tag capitalize">
            {item.tier}
            {item.held && " · Needs clarification"}
          </span>
        ) : item.fit == null ? (
          <span className="status-pill status-pending">
            {item.held ? "Needs clarification" : "Fast pending"}
          </span>
        ) : (
          <span className="score">
            {item.provisional && "Provisional estimate · "}
            {item.fit}/100
            {item.held && " · Needs clarification"}
          </span>
        )}
      </div>
      <p className="digest-source">
        <span>{item.company}</span>
        <a
          href={item.url}
          target="_blank"
          rel="noopener noreferrer"
          aria-label={`${item.source} · ${item.title} at ${item.company}`}
        >
          {item.source} <ArrowUpRight aria-hidden="true" size={15} />
        </a>
      </p>
      {item.reason && <small>{readable(item.reason)}</small>}
      {item.region_note && item.region_note !== item.reason && (
        <small>{readable(item.region_note)}</small>
      )}
      {item.possible_package && (
        <small>Possible external package · Review before applying</small>
      )}
      {!!item.terms?.length && (
        <small>Shared terms · {item.terms.join(", ")}</small>
      )}
    </div>
  ));
}

export function MorningDigest({
  browse,
  configure,
  openListing,
}: {
  browse: (decision?: "watch", minFit?: number) => void;
  configure?: () => void;
  openListing?: (id: string) => void;
}) {
  const { data, reload } = useDigest<{
    latest: Report | null;
    preview: Report;
    next_at: string;
  }>("");
  const [live, preview] = useState(false);
  if (!data) return <div className="end">{reload}</div>;
  const report = live || !data.latest ? data.preview : data.latest;
  return (
    <section className="stack digest">
      <div className="scenic-header">
        <Trail scene="lake" />
        <span className="eyebrow">
          {report === data.preview ? "Last 24 hours" : "Daily report"}
        </span>
        <h2>Morning digest</h2>
        <small>
          {date(report.start)} – {date(report.end)}
        </small>
      </div>
      <div className="spread digest-actions">
        <small>{report.fetched.toLocaleString()} listings checked</small>
        <div className="end">
          {data.latest && (
            <button className="secondary" onClick={() => preview(!live)}>
              {live ? "Show morning report" : "Preview last 24 hours"}
            </button>
          )}
          {reload}
        </div>
      </div>
      <div
        className="digest-totals"
        role="group"
        aria-label="Report totals, open current inbox"
      >
        <button onClick={() => browse()}>
          <strong>{report.new}</strong>
          <span>New jobs</span>
          <ArrowRight size={18} aria-hidden="true" />
        </button>
        <button onClick={() => browse(undefined, report.min_fit)}>
          <strong>{report.matches}</strong>
          <span>
            Matches <span className="digest-qualifier">scoring </span>
            {report.min_fit}+
          </span>
          <ArrowRight size={18} aria-hidden="true" />
        </button>
        {report.watch_count !== undefined && (
          <button onClick={() => browse("watch")}>
            <strong>{report.watch_count}</strong>
            <span>
              Watch<span className="digest-qualifier"> for review</span>
            </span>
            <ArrowRight size={18} aria-hidden="true" />
          </button>
        )}
      </div>

      {!report.top.length && !report.watch?.length && (
        <div className="card empty-state">
          <p>No recommendations in this report.</p>
          <button className="secondary mx-auto mt-3" onClick={() => browse()}>
            Browse current inbox <ArrowRight size={16} aria-hidden="true" />
          </button>
        </div>
      )}
      {!!report.top.length && (
        <details open className="card">
          <summary>
            Top matches ({report.top.length})
            <ChevronDown size={18} aria-hidden="true" />
          </summary>
          <div className="stack digest-list">
            <Recommendations items={report.top} openListing={openListing} />
            <div className="end">
              <button onClick={() => browse(undefined, report.min_fit)}>
                Review discovered jobs
              </button>
            </div>
          </div>
        </details>
      )}

      {!!report.watch?.length && (
        <details className="card">
          <summary>
            Watch jobs ({report.watch.length})
            <ChevronDown size={18} aria-hidden="true" />
          </summary>
          <div className="stack digest-list">
            <p>These jobs need review regardless of estimated fit.</p>
            <Recommendations items={report.watch} openListing={openListing} />
            <div className="end">
              <button onClick={() => browse("watch")}>Review Watch jobs</button>
            </div>
          </div>
        </details>
      )}
      {!!report.gaps?.length && (
        <p>
          New skill gaps ·{" "}
          {report.gaps.map((g) => g.skill + " (" + g.count + ")").join(", ")}
        </p>
      )}
      <div className="spread digest-footer">
        <div>
          <small>Next report {date(data.next_at)}</small>
          <small>
            Workspace usage · {report.tokens.toLocaleString()} tokens ·{" "}
            {cost(String(report.usd))} USD
          </small>
        </div>
        {configure && (
          <button className="secondary" onClick={configure}>
            Digest settings <ArrowRight size={16} aria-hidden="true" />
          </button>
        )}
      </div>
    </section>
  );
}

export function DeliveryHistory() {
  const { data, reload } = useDigest<Delivery[]>("/history");
  return (
    <section className="card stack">
      <div className="spread">
        <h3>Digest delivery</h3>
        {reload}
      </div>
      {data?.length === 0 && <p>No reports or tests yet.</p>}
      {data && data.length > 0 && (
        <details open={Boolean(data[0].error)}>
          <summary>
            {data[0].date ?? "Test email"} · {outcome(data[0])}
            <ChevronDown size={18} aria-hidden="true" />
          </summary>
          {data.map((row) => (
            <p key={row.created_at}>
              {date(row.created_at)} · {row.date ?? "Test email"} ·{" "}
              {outcome(row)} · {row.attempts} attempts
            </p>
          ))}
        </details>
      )}
    </section>
  );
}

type Mail = {
  provider: "smtp" | "resend";
  host: string;
  port: number;
  username: string;
  sender: string;
  recipient: string;
};
type Config = {
  at: string;
  timezone: string;
  min_fit: number;
  limit: number;
  enabled: boolean;
  empty: boolean;
  personalized: boolean;
  include_watch?: boolean;
  mail: Mail | null;
  version: number;
  unreadable: boolean;
};
const zones = Intl.supportedValuesOf?.("timeZone") ?? [
  Intl.DateTimeFormat().resolvedOptions().timeZone,
];
const path = "/digests/settings";
export function DigestSettings({
  run,
  expanded,
}: {
  run: Run;
  expanded?: boolean;
}) {
  const [loaded, load] = useState(false);
  if (expanded)
    return (
      <section className="card stack">
        <h2>Morning digest &amp; email</h2>
        <Settings run={run} />
      </section>
    );
  return (
    <details
      className="card"
      onToggle={(e) => {
        if (e.currentTarget.open) load(true);
      }}
    >
      <summary>
        Morning digest &amp; email
        <ChevronDown size={18} aria-hidden="true" />
      </summary>
      {loaded && <Settings run={run} />}
    </details>
  );
}
function Settings({ run }: { run: Run }) {
  const { data, reload } = useDigest<Config>("/settings");
  return data ? <Form initial={data} run={run} /> : reload;
}
function Form({ initial, run }: { initial: Config; run: Run }) {
  const [saved, save] = useState(initial),
    [p, set] = useState(initial),
    [password, secret] = useState(""),
    [notice, show] = useState("");
  const m = p.mail;
  const dirty = p !== saved || !!password;
  useUnsaved(dirty);
  function edit(change: Partial<Config>) {
    set({ ...p, ...change });
    show("");
  }
  function account(change: Partial<Mail>) {
    if (m) edit({ mail: { ...m, ...change } });
  }
  function choose(provider: string) {
    secret("");
    const preset = provider === "resend";
    edit({
      mail: provider
        ? {
            provider: preset ? "resend" : "smtp",
            host: preset ? "smtp.resend.com" : "",
            port: 587,
            username: preset ? "resend" : "",
            sender: m?.sender ?? "",
            recipient: m?.recipient ?? "",
          }
        : null,
      enabled: false,
      unreadable: false,
    });
  }
  return (
    <form
      className="stack"
      onSubmit={(e) => {
        e.preventDefault();
        run("Saving digest", async () => {
          const { unreadable, ...body } = p;
          const value = await api<Config>(path, { ...body, password }, "PUT");
          secret("");
          save(value);
          set(value);
          show("Digest settings saved.");
        });
      }}
    >
      <section className="inset setting-group">
        <div className="setting-heading">
          <h3>Report schedule</h3>
          <p>
            Find the daily report in Digest. Set a time after discovery
            finishes.
          </p>
        </div>
        <div className="columns">
          <label>
            Report time
            <input
              type="time"
              required
              value={p.at}
              onChange={(e) => edit({ at: e.target.value })}
            />
          </label>
          <label>
            Report time zone
            <select
              value={p.timezone}
              onChange={(e) => edit({ timezone: e.target.value })}
            >
              {[...new Set(["UTC", p.timezone, ...zones])].map((z) => (
                <option key={z}>{z}</option>
              ))}
            </select>
          </label>
        </div>
      </section>
      <section className="inset setting-group">
        <h3>Report content</h3>
        <div className="columns">
          <label>
            Minimum fit
            <input
              type="number"
              required
              min={0}
              max={100}
              value={Number.isNaN(p.min_fit) ? "" : p.min_fit}
              onChange={(e) => edit({ min_fit: e.target.valueAsNumber })}
            />
          </label>
          <label>
            Top jobs per section
            <input
              type="number"
              required
              min={1}
              max={10}
              value={p.limit || ""}
              onChange={(e) => edit({ limit: Number(e.target.value) })}
            />
          </label>
        </div>
        <SettingToggle
          title="Personalized matches"
          description="Include terms matched to my profile in the report and email."
          checked={p.personalized}
          onChange={(e) => edit({ personalized: e.target.checked })}
        />
      </section>
      <section className="inset setting-group">
        <h3>Email account settings</h3>
        {p.unreadable && (
          <p className="warning">
            Cannot decrypt this account. Restore the server key or replace the
            account below.
          </p>
        )}
        <label>
          Email account
          <select
            value={p.unreadable ? "locked" : (m?.provider ?? "")}
            onChange={(e) => choose(e.target.value)}
          >
            {p.unreadable && (
              <option value="locked" disabled>
                Unavailable
              </option>
            )}
            <option value="">No account · in app only</option>
            <option value="smtp">Existing or custom SMTP</option>
            <option value="resend">Resend SMTP</option>
          </select>
        </label>
        {saved.mail && !m && (
          <p className="warning">
            Saving removes the stored email account and stops daily emails.
          </p>
        )}
        {m && (
          <>
            {m.provider === "resend" ? (
              <p>
                Use a sending API key and a sender on your verified domain.
                Shortlist uses smtp.resend.com with STARTTLS on port 587.
              </p>
            ) : (
              <div className="columns">
                <label>
                  SMTP host
                  <input
                    required
                    value={m.host}
                    onChange={(e) => account({ host: e.target.value })}
                  />
                </label>
                <label>
                  Port
                  <select
                    value={m.port}
                    onChange={(e) => account({ port: Number(e.target.value) })}
                  >
                    {[587, 465, 2525].map((port) => (
                      <option key={port} value={port}>
                        {port} · {port === 465 ? "TLS" : "STARTTLS"}
                      </option>
                    ))}
                  </select>
                </label>
                <label>
                  SMTP username
                  <input
                    required
                    value={m.username}
                    onChange={(e) => account({ username: e.target.value })}
                  />
                </label>
              </div>
            )}
            <div className="columns">
              <label>
                {m.provider === "resend"
                  ? "Resend API key"
                  : "SMTP app password"}
                <input
                  type="password"
                  autoComplete="new-password"
                  value={password}
                  placeholder={
                    saved.mail ? "Blank keeps same account password" : ""
                  }
                  onChange={(e) => {
                    secret(e.target.value);
                    show("");
                  }}
                />
              </label>
              <label>
                Sender email
                <input
                  required
                  type="email"
                  value={m.sender}
                  onChange={(e) => account({ sender: e.target.value })}
                />
              </label>
              <label>
                Recipient email
                <input
                  required
                  type="email"
                  value={m.recipient}
                  onChange={(e) => account({ recipient: e.target.value })}
                />
              </label>
            </div>
            <div className="spread">
              <small>
                Save first to test delivery. The test contains no job or profile
                details.
              </small>
              <button
                type="button"
                className="secondary"
                disabled={dirty}
                onClick={() =>
                  run("Sending test email", async () => {
                    show("");
                    show(outcome(await api<Delivery>("/digests/test", {})));
                  })
                }
              >
                Send test email
              </button>
            </div>
          </>
        )}
      </section>
      <section className="inset setting-group">
        <h3>Email delivery</h3>
        <SettingToggle
          title="Email the daily digest"
          checked={p.enabled}
          disabled={!m}
          onChange={(e) => edit({ enabled: e.target.checked })}
          description={
            m
              ? "Send the report at the scheduled time."
              : "Choose an email account above to enable delivery."
          }
        />
        {m && (
          <div className="setting-children setting-group">
            <SettingToggle
              title="Include Watch jobs"
              description="Add a separate email section, even when there are no matches."
              checked={p.include_watch ?? false}
              onChange={(e) => edit({ include_watch: e.target.checked })}
            />
            <SettingToggle
              title="Email even when there are no matches"
              checked={p.empty}
              onChange={(e) => edit({ empty: e.target.checked })}
            />
          </div>
        )}
      </section>
      <div className="end">
        <button disabled={!dirty || p.unreadable}>Save digest</button>
      </div>
      {dirty && (
        <p role="status">Unsaved changes. Save digest to apply them.</p>
      )}
      {notice && <p role="status">{notice}</p>}
    </form>
  );
}

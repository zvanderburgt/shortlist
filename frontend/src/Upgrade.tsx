import { useEffect, useState } from "react";
import { api } from "./api";

type Status = {
  state: "ready" | "running" | "disabled" | "current" | "updated" | "failed";
  revision?: string;
};
const path = "/ops/upgrade";

export function Upgrade() {
  const [open, setOpen] = useState(false);
  const [status, setStatus] = useState<Status>();
  const [confirm, setConfirm] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(false);
  const [retry, setRetry] = useState(0);
  const running = status?.state === "running";

  useEffect(() => {
    if (!open || busy) return;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    async function check() {
      let again = running;
      try {
        const result = await api<Status>(
          path,
          undefined,
          "GET",
          controller.signal,
        );
        if (controller.signal.aborted) return;
        setStatus(result);
        setError(false);
        again = result.state === "running";
      } catch {
        if (!controller.signal.aborted) setError(true);
      }
      if (again && !controller.signal.aborted) timer = setTimeout(check, 4000);
    }
    void check();
    return () => {
      controller.abort();
      clearTimeout(timer);
    };
  }, [open, running, retry, busy]);

  async function start() {
    setBusy(true);
    setConfirm(false);
    try {
      setStatus(await api<Status>(path + "?confirm=main", {}, "POST"));
    } catch {
      setError(true);
    } finally {
      setBusy(false);
    }
  }
  return (
    <details
      className="card"
      onToggle={(event) => {
        setOpen(event.currentTarget.open);
        setConfirm(false);
      }}
    >
      <summary>Shortlist updates</summary>
      <div className="stack">
        {status?.revision && (
          <p>
            Host revision · <code>{status.revision}</code>
          </p>
        )}
        <div role="status">
          {error ? (
            running ? (
              "Reconnecting after restart… Sign in again if prompted."
            ) : (
              "Couldn’t verify the upgrade status. Check the host before retrying."
            )
          ) : busy ? (
            "Requesting upgrade…"
          ) : !status ? (
            "Checking host updater…"
          ) : status.state === "disabled" ? (
            <>
              Host updater is off. Run <code>python3 scripts/updater.py</code>{" "}
              on the Docker host to enable upgrades from Settings.
            </>
          ) : running ? (
            "Upgrade in progress. Shortlist may go offline briefly. This page will check again automatically."
          ) : status.state === "failed" ? (
            "Upgrade stopped. Review the host updater logs and recovery instructions before restarting the updater."
          ) : status.state === "current" ? (
            "Already up to date at the last check."
          ) : status.state === "updated" ? (
            "Upgrade complete. Reload to use the latest version."
          ) : (
            "Upgrade to the latest commit on origin/main."
          )}
        </div>
        {status?.state === "updated" && (
          <button onClick={() => window.location.reload()}>
            Reload Shortlist
          </button>
        )}
        {!busy &&
          !running &&
          (error ||
            !status ||
            ["disabled", "failed"].includes(status.state)) && (
            <button
              className="secondary"
              onClick={() => setRetry((n) => n + 1)}
            >
              Refresh status
            </button>
          )}
        {!busy &&
          !error &&
          status &&
          ["ready", "current", "updated"].includes(status.state) &&
          (confirm ? (
            <>
              <p>
                Save your work and pause imports and discovery first. If an
                update is available, Shortlist will back up the database and
                settings, install the latest main branch and restart services.
                You may need to sign in again.
              </p>
              <div className="end">
                <button className="ghost" onClick={() => setConfirm(false)}>
                  Cancel
                </button>
                <button onClick={start}>Confirm upgrade</button>
              </div>
            </>
          ) : (
            <button onClick={() => setConfirm(true)}>Upgrade to latest</button>
          ))}
      </div>
    </details>
  );
}

import { useEffect, useRef, useState } from "react";
import { api, ApiError } from "./api";

export function ManageUsage() {
  return (
    <a
      href="https://chatgpt.com/settings/usage"
      target="_blank"
      rel="noreferrer"
    >
      Manage usage
    </a>
  );
}
interface Session {
  connected: boolean;
  account?: string;
  pending?: boolean;
  welcome?: boolean;
  message?: string;
  revoked?: boolean;
}
export function ChatGPT({
  slot,
  change,
  lock,
}: {
  slot: string;
  change: (connected: boolean) => void;
  lock: () => void;
}) {
  const path = "/connection/chatgpt/" + slot;
  const [session, setSession] = useState<Session>({ connected: false });
  const [error, report] = useState("");
  const [busy, setBusy] = useState(false);
  const [link, setLink] = useState("");
  const dialog = useRef<HTMLDialogElement>(null);
  const latest = useRef(0);
  function failed(e: unknown) {
    if (e instanceof ApiError && e.status === 401) lock();
    else
      report(
        e instanceof ApiError
          ? e.message
          : "Could not reach Shortlist. Retry sign-in.",
      );
  }
  function update(value: Session) {
    setSession(value);
    change(value.connected && !value.pending);
    if (!value.pending) setLink("");
    if (value.welcome) dialog.current?.showModal();
  }
  useEffect(() => {
    let timer: number;
    const id = ++latest.current;
    async function poll() {
      try {
        const result = await api<Session>(path);
        if (latest.current !== id) return;
        update(result);
        if (result.pending) timer = window.setTimeout(poll, 1200);
      } catch (e) {
        if (latest.current === id) failed(e);
      }
    }
    if (!busy) void poll();
    return () => {
      latest.current++;
      clearTimeout(timer);
    };
  }, [path, busy]);
  async function action(start: boolean) {
    latest.current++;
    report("");
    setBusy(true);
    change(false);
    const tab = start ? window.open("about:blank", "_blank") : null;
    if (tab) tab.opener = null;
    try {
      if (start) {
        const { authorization_url } = await api<{ authorization_url: string }>(
          path + "/start",
          {},
        );
        setLink(authorization_url);
        if (tab) tab.location.replace(authorization_url);
      } else {
        const result = await api<Session>(path + "/disconnect", {});
        update(result);
        if (result.revoked === false)
          report(
            "Disconnected locally. Remote revocation was not confirmed. Disconnect Shortlist in ChatGPT settings.",
          );
      }
    } catch (e) {
      tab?.close();
      failed(e);
    } finally {
      setBusy(false);
    }
  }
  return (
    <div className="stack inset">
      <p>
        {session.connected
          ? "Using ChatGPT plan"
          : "Use your eligible ChatGPT plan or credits."}{" "}
        {session.account} · <ManageUsage />
      </p>
      <p>
        Direct sign-in returns to this computer on port 1455. If Shortlist runs
        on another computer, use an SSH tunnel or choose ChatGPT via Codex for
        device code sign-in. Connecting and disconnecting take effect
        immediately.
      </p>
      <details>
        <summary>Remote Docker sign-in</summary>
        <p>
          On the computer running your browser, keep this SSH tunnel open during
          sign-in. Replace user@server with your SSH destination.
        </p>
        <code>ssh -N -L 127.0.0.1:1455:127.0.0.1:1455 user@server</code>
      </details>
      <div className="spread">
        <button type="button" disabled={busy} onClick={() => void action(true)}>
          Continue with ChatGPT
        </button>
        {session.account && (
          <button
            type="button"
            className="secondary"
            disabled={busy}
            onClick={() => void action(false)}
          >
            Disconnect ChatGPT
          </button>
        )}
      </div>
      {session.pending && (
        <p role="status">
          Waiting for sign-in…{" "}
          {link && (
            <a href={link} target="_blank" rel="noreferrer">
              Open sign-in
            </a>
          )}
        </p>
      )}
      {(error || session.message) && (
        <p role="alert">{error || session.message}</p>
      )}
      <dialog ref={dialog} className="card">
        <h2>You’re using your ChatGPT plan</h2>
        <p>
          Eligible requests for the models you connect will use your plan or
          credits. Manage usage in ChatGPT settings.
        </p>
        <button type="button" onClick={() => dialog.current?.close()}>
          Got it
        </button>
      </dialog>
    </div>
  );
}

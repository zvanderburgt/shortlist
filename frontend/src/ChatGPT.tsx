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
  const proof = useRef("");
  const callback = useRef<HTMLInputElement>(null);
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
    if (!value.pending) {
      proof.current = "";
      setLink("");
    }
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
  async function deliver() {
    const input = callback.current;
    if (!input || !proof.current || busy) return;
    const url = input.value.trim();
    input.value = "";
    if (!url) return;
    if (url.length > 8192) {
      report(
        "Return URL too long. Copy only the address from the localhost tab.",
      );
      return;
    }
    latest.current++;
    setBusy(true);
    report("");
    try {
      await api(path + "/callback", { url, proof: proof.current });
      proof.current = "";
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) lock();
      else
        report(
          "Could not confirm sign-in. Check the full return URL or start again.",
        );
    } finally {
      setBusy(false);
    }
  }
  async function action(start: boolean) {
    proof.current = "";
    if (callback.current) callback.current.value = "";
    latest.current++;
    report("");
    setBusy(true);
    change(false);
    const tab = start ? window.open("about:blank", "_blank") : null;
    if (tab) tab.opener = null;
    try {
      if (start) {
        const { authorization_url, manual_proof } = await api<{
          authorization_url: string;
          manual_proof?: string;
        }>(path + "/start", {});
        proof.current = manual_proof ?? "";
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
        on another computer, keep this tab open. After approving, copy the full
        address from the localhost tab, even if it fails to load. Paste it here
        within five minutes. For HTTP, use your server’s Tailscale IP or full
        .ts.net name while connected to your private tailnet.
      </p>
      <details>
        <summary>Optional automatic return via SSH</summary>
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
      {session.pending &&
        (proof.current ? (
          <div className="stack">
            <label>
              ChatGPT return URL
              <input
                ref={callback}
                type="password"
                autoComplete="off"
                spellCheck={false}
                placeholder="Paste the full localhost callback URL"
                onKeyDown={(event) => {
                  if (event.key === "Enter") {
                    event.preventDefault();
                    void deliver();
                  }
                }}
              />
            </label>
            <small>
              Only paste the URL from the sign-in you just started. Keep it
              private. If you refreshed this tab or five minutes have passed,
              choose Continue with ChatGPT again and use the new address.
            </small>
            <button
              type="button"
              disabled={busy}
              onClick={() => void deliver()}
            >
              Finish sign-in
            </button>
          </div>
        ) : (
          <p>
            Start a new sign-in using your Tailscale IP or full .ts.net name,
            private HTTPS, or localhost. Keep the original tab open. Your
            reverse proxy must preserve the original Host and port.
          </p>
        ))}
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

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
  const [proof, setProof] = useState("");
  const [problem, setProblem] = useState("");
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
      if (callback.current) callback.current.value = "";
      setProof("");
      setLink("");
      setProblem("");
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
    if (!input || !proof || busy) return;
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
      await api(path + "/callback", { url, proof });
      setProof("");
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
    setProof("");
    setProblem("");
    setLink("");
    if (callback.current) callback.current.value = "";
    latest.current++;
    report("");
    setBusy(true);
    change(false);
    const tab = start ? window.open("about:blank", "_blank") : null;
    if (tab) tab.opener = null;
    try {
      if (start) {
        const { authorization_url, manual_proof, manual_problem } = await api<{
          authorization_url: string;
          manual_proof?: string;
          manual_problem?: string;
        }>(path + "/start", {});
        setProof(manual_proof ?? "");
        setProblem(
          manual_problem ??
            (manual_proof
              ? ""
              : "The server did not enable pasting. Check that the API was upgraded and open Shortlist using its Tailscale IP."),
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
      {(!session.connected || session.pending || link) && (
        <div className="stack">
          <label>
            ChatGPT return URL
            <input
              ref={callback}
              type="password"
              disabled={busy || !proof}
              autoComplete="off"
              spellCheck={false}
              placeholder={
                proof
                  ? "Paste the full localhost callback URL"
                  : "Start sign-in in this tab to enable pasting"
              }
              onKeyDown={(event) => {
                if (event.key === "Enter") {
                  event.preventDefault();
                  void deliver();
                }
              }}
            />
          </label>
          {proof ? (
            <small>
              Paste the complete address from the localhost tab, even if that
              page failed to load. Keep the address private.
            </small>
          ) : problem ? (
            <p className="warning" role="alert">
              {problem}
            </p>
          ) : session.pending && !busy && !link ? (
            <p role="status">
              This tab has no active return link. Choose Continue with ChatGPT
              here to start again.
            </p>
          ) : null}
          <div className="spread">
            <button
              type="button"
              disabled={busy || !proof}
              onClick={() => void deliver()}
            >
              Finish sign-in
            </button>
            {link && (
              <a href={link} target="_blank" rel="noreferrer">
                Open sign-in
              </a>
            )}
          </div>
        </div>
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

import { ErrorNotice } from "./ErrorNotice";
import { QRCodeSVG } from "qrcode.react";
import { useEffect, useRef, useState } from "react";
import { api, ApiError } from "./api";
import { ManageUsage } from "./ChatGPT";

const verificationUrl = "https://auth.openai.com/codex/device";

type Status = {
  connected: boolean;
  pending?: boolean;
  message?: string;
  expires_in?: number;
};
type Code = { code: string; verification_url: string; expires_in: number };

export function Device({
  slot,
  change,
  lock,
}: {
  slot: string;
  change: (connected: boolean) => void;
  lock: () => void;
}) {
  const path = "/connection/device/" + slot;
  const [status, setStatus] = useState<Status>({ connected: false });
  const [code, setCode] = useState<Code>();
  const [busy, setBusy] = useState(true);
  const [error, report] = useState("");
  const revision = useRef(0);
  const timer = useRef<number>(0);
  const expiry = useRef<number>(0);

  async function request(action = "") {
    const id = ++revision.current;
    clearTimeout(timer.current);
    if (action) {
      setBusy(true);
      setCode(undefined);
      clearTimeout(expiry.current);
      change(false);
    }
    report("");
    try {
      let state: Status;
      if (action === "start") {
        const result = await api<Code>(path + "/start", {});
        if (id !== revision.current) return;
        if (result.verification_url !== verificationUrl) throw new Error();
        setCode(result);
        expiry.current = window.setTimeout(
          () => setCode(undefined),
          result.expires_in * 1000,
        );
        state = {
          connected: false,
          pending: true,
          expires_in: result.expires_in,
        };
      } else {
        state = await api<Status>(
          path + (action ? "/" + action : ""),
          action ? {} : undefined,
        );
      }
      if (id !== revision.current) return;
      setStatus(state);
      if (state.pending)
        timer.current = window.setTimeout(() => void request(), 1800);
      else {
        setCode(undefined);
        clearTimeout(expiry.current);
        change(state.connected);
      }
    } catch (e) {
      if (id !== revision.current) return;
      if (e instanceof ApiError && e.status === 401) lock();
      else
        report(
          e instanceof ApiError
            ? e.message
            : "Unable to check Codex. Retry status.",
        );
    } finally {
      if (id === revision.current) setBusy(false);
    }
  }
  useEffect(() => {
    void request();
    return () => {
      revision.current++;
      clearTimeout(timer.current);
      clearTimeout(expiry.current);
    };
  }, [path]);
  return (
    <div className="stack inset">
      <p>
        Private Codex App Server ·{" "}
        {status.connected
          ? "Using ChatGPT plan"
          : "Requires an eligible ChatGPT account."}{" "}
        <ManageUsage />
      </p>
      <p>
        Enable device code login in ChatGPT Settings → Security or ask your
        workspace admin to enable it. Codex handles sign-in and requests on this
        private server. No SSH tunnel is needed.
      </p>
      {status.pending ? (
        <div role="status" className="stack">
          {code ? (
            <>
              <QRCodeSVG
                value={verificationUrl}
                size={144}
                marginSize={4}
                title="OpenAI device verification link"
              />
              <p>
                Scan the QR or open{" "}
                <a href={verificationUrl} target="_blank" rel="noreferrer">
                  OpenAI device verification
                </a>{" "}
                and enter this code. Keep it private.
              </p>
              <strong>
                <code>{code.code}</code>
              </strong>
            </>
          ) : (
            <p>Sign-in pending. Cancel and restart if you lost the code.</p>
          )}
          <small>
            Waiting for approval · up to{" "}
            {Math.ceil((status.expires_in ?? 0) / 60)} minutes left
          </small>
          <button
            type="button"
            className="secondary"
            disabled={busy}
            onClick={() => void request("cancel")}
          >
            Cancel sign-in
          </button>
        </div>
      ) : (
        <button
          type="button"
          disabled={busy}
          onClick={() =>
            void request(status.connected ? "disconnect" : "start")
          }
        >
          {status.connected ? "Log out of Codex" : "Get device code"}
        </button>
      )}
      {status.message && <p role="status">{status.message}</p>}
      {error && (
        <ErrorNotice message={error}>
          <button
            className="secondary"
            type="button"
            onClick={() => void request()}
          >
            Retry status
          </button>
        </ErrorNotice>
      )}
      <small>
        Login and logout take effect immediately. Test &amp; save applies the
        model selection.
      </small>
    </div>
  );
}

import { useEffect, useState } from "react";
import { api, type Run } from "./api";

export function MasterResume({ run, active }: { run: Run; active: boolean }) {
  const [open, setOpen] = useState(false);
  const [automatic, setAutomatic] = useState<boolean>();
  const [outlineOnly, setOutlineOnly] = useState(false);
  const [interrupted, setInterrupted] = useState(false);
  const [failed, setFailed] = useState(false);
  const [refresh, retry] = useState(0);
  const [saving, setSaving] = useState(false);
  useEffect(() => {
    if (!open || !active) return;
    const controller = new AbortController();
    setFailed(false);
    setAutomatic(undefined);
    void api<{ automatic: boolean; suggestions?: boolean; state?: string }>(
      "/master",
      undefined,
      "GET",
      controller.signal,
    )
      .then((status) => {
        if (controller.signal.aborted) return;
        setAutomatic(status.automatic);
        setOutlineOnly(status.automatic && !status.suggestions);
        setInterrupted(status.state === "failed" && !!status.suggestions);
      })
      .catch(() => {
        if (!controller.signal.aborted) setFailed(true);
      });
    return () => controller.abort();
  }, [open, active, refresh]);
  function update(enabled: boolean) {
    run("Saving background preference", async () => {
      setSaving(true);
      try {
        const result = await api<{ automatic: boolean }>(
          "/master",
          enabled ? { enabled, suggestions: true } : { enabled },
          "PUT",
        );
        setAutomatic(result.automatic);
        setOutlineOnly(false);
        setInterrupted(false);
      } finally {
        setSaving(false);
      }
    });
  }
  return (
    <details onToggle={(e) => setOpen(e.currentTarget.open)}>
      <summary>Background suggestions</summary>
      <p>
        Enabling suggestions sends approved details from selected sources to
        Deep, then checks changed details in groups of up to 20. Each group uses
        an edit request and may need a verification request and retries. These
        may incur charges. Suggestions wait for your review.
      </p>
      {outlineOnly && automatic && (
        <p>
          Legacy outline preferences are saved. Upgraded subscriptions are
          paused until renewed. Turn off the legacy setting and enable
          suggestions to receive edits in the master résumé.
        </p>
      )}
      {interrupted && automatic && (
        <p className="warning">
          The last update stopped. Check usage before turning suggestions off
          and back on to retry.
        </p>
      )}
      {failed ? (
        <button className="secondary" onClick={() => retry((n) => n + 1)}>
          Retry loading preference
        </button>
      ) : automatic === undefined ? (
        <p role="status">Loading preference…</p>
      ) : (
        <label className="check">
          <input
            type="checkbox"
            checked={automatic}
            disabled={saving}
            onChange={(e) => update(e.target.checked)}
          />
          {outlineOnly
            ? "Keep the legacy outline preference"
            : "Suggest updates automatically when experience changes"}
        </label>
      )}
    </details>
  );
}

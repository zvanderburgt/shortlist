import { useEffect, useState } from "react";
import { api, type Data, type Run } from "./api";

const states = {
  empty: "Approve experience for resume use to include it in a master.",
  stale: "Your master needs an update.",
  pending: "Waiting for the background worker.",
  building: "Updating master résumé…",
  failed:
    "Deep could not update your master. Check your connection and usage limits, then try again.",
  ready: "Up to date.",
};

export interface Master {
  automatic: boolean;
  state: keyof typeof states;
  markdown?: string;
  count?: number;
  unclassified?: number;
  usage?: { model: string; cost_usd: string };
}

function download(markdown: string) {
  const link = document.createElement("a");
  link.href = URL.createObjectURL(
    new Blob([markdown], { type: "text/markdown;charset=utf-8" }),
  );
  link.download = "master-resume.md";
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 1000);
}

export function MasterResume({
  data,
  run,
}: {
  data: Pick<Data, "claims" | "docs" | "profile">;
  run: Run;
}) {
  const [open, setOpen] = useState(false);
  const [master, setMaster] = useState<Master>();
  const [failed, setFailed] = useState(false);
  const [refresh, setRefresh] = useState(0);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    setMaster(undefined);
    setFailed(false);
    if (!open || busy) return;
    const controller = new AbortController();
    let timer: number | undefined;
    async function read() {
      try {
        const result = await api<Master>(
          "/master",
          undefined,
          "GET",
          controller.signal,
        );
        if (controller.signal.aborted) return;
        setMaster(result);
        if (
          result.state === "building" ||
          (result.automatic && result.state === "pending")
        ) {
          timer = window.setTimeout(read, 3000);
        }
      } catch {
        if (!controller.signal.aborted) setFailed(true);
      }
    }
    void read();
    return () => {
      controller.abort();
      window.clearTimeout(timer);
    };
  }, [open, data.claims, data.docs, data.profile, refresh, busy]);

  function update(enabled?: boolean) {
    run(
      enabled === undefined
        ? "Building master resume"
        : "Saving master resume settings",
      async () => {
        setBusy(true);
        try {
          if (enabled === undefined) await api("/master", {});
          else await api("/master", { enabled }, "PUT");
        } finally {
          setBusy(false);
          setRefresh((n) => n + 1);
        }
      },
    );
  }

  return (
    <details className="inset" onToggle={(e) => setOpen(e.currentTarget.open)}>
      <summary>Deep master resume</summary>
      <p>
        Deep organizes all résumé-approved experience and skills from your
        selected sources into a reusable Markdown file. Your wording stays
        intact. Contact details and education stay local.
      </p>
      <p>
        Automatic updates send approved records to your Deep provider after
        changes. With updates off, Deep refreshes an outdated master when you
        build a resume or request a refresh here. Each refresh can use your
        request budget and incur charges.
      </p>
      {failed ? (
        <button className="secondary" onClick={() => setRefresh((n) => n + 1)}>
          Retry loading master
        </button>
      ) : !master ? (
        <p role="status">{busy ? "Updating…" : "Loading…"}</p>
      ) : (
        <>
          <label className="check">
            <input
              type="checkbox"
              checked={master.automatic}
              onChange={(e) => update(e.target.checked)}
            />
            Automatically update as experience changes
          </label>
          <p role="status">
            {states[master.state]}{" "}
            {[
              master.count != null && master.count + " records",
              master.unclassified != null &&
                master.unclassified + " unclassified",
              master.usage &&
                master.usage.model +
                  " · $" +
                  master.usage.cost_usd +
                  " recorded for the last build",
            ]
              .filter(Boolean)
              .join(" · ")}
          </p>
          {master.markdown ? (
            <>
              <button
                className="secondary"
                onClick={() => download(master.markdown!)}
              >
                Download master Markdown
              </button>
              <pre
                style={{
                  whiteSpace: "pre-wrap",
                  overflowWrap: "anywhere",
                  maxHeight: "24rem",
                  overflow: "auto",
                }}
              >
                {master.markdown}
              </pre>
            </>
          ) : (
            master.state !== "building" && (
              <button className="secondary" onClick={() => update()}>
                {master.state === "failed"
                  ? "Retry master update"
                  : "Build master now"}
              </button>
            )
          )}
        </>
      )}
    </details>
  );
}

import { useEffect, useLayoutEffect, useState } from "react";
import { api, ApiError, usageChanged, type Variant } from "./api";
import type { Navigate } from "./hooks/useNavigation";

export function BuildDisclosure({ scoring = false }: { scoring?: boolean }) {
  return (
    <small className="w-full">
      {scoring && "Fast may score the job. "}
      Deep uses all résumé-approved experience and skills from your selected
      sources and the full job description after privacy checks. It verifies
      edits and chooses cuts. Pending master changes stay out. Provider charges
      may apply. Contact details and education stay local.
    </small>
  );
}

export function isFullDraft(version?: string | null) {
  return (
    version === "v10" ||
    version === "v11" ||
    version === "v12" ||
    version === "v13"
  );
}

type Progress = {
  id: string;
  job_id: string;
  stage: "writer" | "reviewer" | "fit" | "saved";
  status: "running" | "completed" | "failed" | "interrupted" | "cancelled";
  variant_id: string | null;
  error: string | null;
};

export function useResumeBuild(
  activeJob: string | undefined,
  navigate: Navigate,
  draftJobs: string[],
) {
  const [request, setRequest] = useState<{
    id: string;
    controller: AbortController;
  }>();
  const [built, setBuilt] = useState<Variant>();
  const [progress, setProgress] = useState<Progress>();
  const [savedInHistory, showHistoryNotice] = useState<string>();
  const [retry, reconnect] = useState(0);
  const [offline, setOffline] = useState(false);
  const [cancelling, cancelPending] = useState(false);
  const [cancelError, cancelFailed] = useState(false);
  const current = progress?.job_id === activeJob ? progress : undefined;
  const watching = current?.status === "running";

  useEffect(() => {
    setOffline(false);
    cancelFailed(false);
    if (!activeJob || request) return;
    const controller = new AbortController();
    const { signal } = controller;
    let timer: number | undefined;
    let failures = 0;
    async function poll() {
      try {
        const { build } = await api<{ build: Progress | null }>(
          "/jobs/" + activeJob + "/builds/latest",
          undefined,
          "GET",
          signal,
        );
        if (signal.aborted) return;
        setOffline(false);
        failures = 0;
        if (build?.status === "running") {
          setProgress(build);
          timer = window.setTimeout(poll, 1500);
          return;
        }
        if (watching && build?.id === current.id) {
          usageChanged();
          if (build.status === "completed" && build.variant_id) {
            // Completion is definitive even if opening the export fails.
            // Leave an in-progress edit or a linked submission on screen.
            const keepOpen =
              window.location.hash || draftJobs.includes(build.job_id);
            const variant = keepOpen
              ? undefined
              : await api<Variant>(
                  "/variants/" + build.variant_id,
                  undefined,
                  "GET",
                  signal,
                ).catch(() => undefined);
            if (signal.aborted) return;
            if (variant) setBuilt(variant);
            else showHistoryNotice(build.id);
          }
        }
        setProgress(build ?? undefined);
      } catch (error) {
        if (
          signal.aborted ||
          (error instanceof ApiError && error.status === 404)
        )
          return;
        setOffline(true);
        if (++failures < 4) timer = window.setTimeout(poll, 3000);
      }
    }
    if (watching) timer = window.setTimeout(poll, 650);
    else void poll();
    return () => {
      controller.abort();
      window.clearTimeout(timer);
    };
  }, [activeJob, request, watching, current?.id, retry, draftJobs]);

  async function cancel() {
    if (!current || cancelling) return;
    cancelPending(true);
    cancelFailed(false);
    try {
      await api(
        "/jobs/" + current.job_id + "/builds/" + current.id + "/cancel",
        undefined,
        "POST",
      );
      reconnect((n) => n + 1);
    } catch {
      cancelFailed(true);
    } finally {
      cancelPending(false);
    }
  }

  const controls = (
    <>
      {watching && (
        <div className="info stack">
          <div role="status">
            <strong>
              {
                {
                  writer: "Writing résumé",
                  reviewer: "Verifying evidence",
                  fit: "Checking page fit",
                  saved: "Saving résumé",
                }[current.stage]
              }
              …
            </strong>
            <p>
              You can leave and return to Résumé history. Cancelling stops
              further steps. Requests already sent may count toward usage.
            </p>
          </div>
          <button
            type="button"
            className="secondary"
            disabled={cancelling}
            onClick={cancel}
          >
            Cancel build
          </button>
          {cancelError && (
            <p role="alert">
              Cancellation could not be confirmed. Check the build again.
            </p>
          )}
        </div>
      )}
      {offline && (
        <div className="warning spread">
          Unable to confirm build status. Check again before starting another
          build.
          <button
            type="button"
            className="secondary"
            onClick={() => reconnect((n) => n + 1)}
          >
            Reconnect
          </button>
        </div>
      )}
      {current?.error && (
        <p className="warning" role="status">
          Last build · {current.error}
        </p>
      )}
      {current?.status === "cancelled" && (
        <small role="status">Last build cancelled.</small>
      )}
      {current?.status === "completed" && savedInHistory === current.id && (
        <p className="info" role="status">
          New résumé saved. Choose it in Variant history when you’re ready.
        </p>
      )}
    </>
  );

  useLayoutEffect(() => {
    if (!request) return;
    const { controller, id } = request;
    const abort = () => controller.abort();
    if (activeJob !== id) {
      abort();
      return;
    }
    window.addEventListener("pagehide", abort);
    return () => {
      window.removeEventListener("pagehide", abort);
      abort();
    };
  }, [activeJob, request]);

  async function buildResume(id: string) {
    if (
      request ||
      (draftJobs.includes(id) &&
        !window.confirm(
          "Build a separate résumé using saved experience? Unsaved changes won’t be included.",
        ))
    )
      return;

    const target = "/shortlist/" + id + "/tailor";
    navigate(target);
    if (window.location.pathname !== target) return;
    const controller = new AbortController();
    const { signal } = controller;
    setRequest({ id, controller });

    try {
      const result = await api<Variant | Progress>(
        "/jobs/" + id + "/tailor",
        undefined,
        "POST",
        signal,
      );
      if (!signal.aborted && window.location.pathname === target) {
        if ("status" in result) setProgress(result);
        else setBuilt(result);
      }
    } catch (error) {
      if (signal.aborted || window.location.pathname !== target) return;
      if (error instanceof ApiError && !error.gatewayFailure) throw error;
      throw new ApiError(
        503,
        "Connection interrupted during the build. Check resume history and Usage before starting another build.",
      );
    } finally {
      controller.abort();

      setRequest(undefined);
    }
  }

  return {
    buildResume,
    building: request?.id ?? (watching ? activeJob : undefined),
    submitting: request?.id,
    controls,
    built,
    setBuilt,
  };
}

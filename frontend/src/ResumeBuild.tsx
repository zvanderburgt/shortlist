import { useLayoutEffect, useState } from "react";
import { api, ApiError, type Variant } from "./api";
import type { Navigate } from "./hooks/useNavigation";
import type { Master } from "./MasterResume";

export function BuildDisclosure({ scoring = false }: { scoring?: boolean }) {
  return (
    <small className="w-full">
      {scoring && "Fast may score the job. "}
      Deep uses all résumé-approved experience and skills from your selected
      sources. It may rebuild your master, verify edits and choose cuts.
      Provider charges may apply. Contact details and education stay local.
    </small>
  );
}

export function isFullDraft(version?: string | null) {
  return version === "v10" || version === "v11" || version === "v12";
}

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
  const [updating, setUpdating] = useState(false);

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
          "Discard unsaved resume selections and evidence answers?",
        ))
    )
      return;

    const target = "/shortlist/" + id + "/tailor";
    navigate(target);
    if (window.location.pathname !== target) return;
    const controller = new AbortController();
    const { signal } = controller;
    setRequest({ id, controller });

    // The single POST owns the wait for a matching refresh. Status is advisory.
    let timer: number | undefined;
    async function checkMaster() {
      try {
        const master = await api<Master>("/master", undefined, "GET", signal);
        if (signal.aborted) return;
        const refreshing = master.state !== "ready";
        setUpdating(refreshing);
        if (refreshing) timer = window.setTimeout(checkMaster, 3000);
      } catch {
        // A status read must never fail or restart a paid build.
        if (!signal.aborted) setUpdating(false);
      }
    }
    try {
      void checkMaster();
      const result = await api<Variant>(
        "/jobs/" + id + "/tailor",
        undefined,
        "POST",
        signal,
      );
      if (!signal.aborted && window.location.pathname === target)
        setBuilt(result);
    } catch (error) {
      if (signal.aborted || window.location.pathname !== target) return;
      if (error instanceof ApiError && !error.gatewayFailure) throw error;
      throw new ApiError(
        503,
        "Connection interrupted during the build. Check resume history and Usage before starting another build.",
      );
    } finally {
      controller.abort();
      window.clearTimeout(timer);
      setUpdating(false);
      setRequest(undefined);
    }
  }

  return { buildResume, building: request?.id, updating, built, setBuilt };
}

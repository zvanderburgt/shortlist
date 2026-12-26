import { useCallback, useEffect, useRef, useState } from "react";
import { api, usageEvent, type Usage } from "../api";
import type { ConnectionInfo } from "../Connection";

type Snapshot = {
  connection: ConnectionInfo;
  details: boolean;
  usage: Usage;
};

export function useUsage(
  connection: ConnectionInfo | undefined,
  details: boolean,
) {
  const [snapshot, setSnapshot] = useState<Snapshot>();
  const [failed, setFailed] = useState(false);
  const pending = useRef<
    | {
        connection: ConnectionInfo;
        details: boolean;
        promise: Promise<void>;
        controller: AbortController;
      }
    | undefined
  >(undefined);
  const refresh = useCallback(() => {
    if (!connection) return Promise.resolve();
    const current = pending.current;
    if (current?.connection === connection && (current.details || !details))
      return current.promise;
    current?.controller.abort();
    const controller = new AbortController();
    const { signal } = controller;
    setFailed(false);
    const promise = api<Usage>(
      "/ops/llm-usage?" + (details ? "templates=false" : "limit=0"),
      undefined,
      "GET",
      signal,
    )
      .then((usage) => {
        if (!signal.aborted) setSnapshot({ connection, details, usage });
      })
      .catch(() => {
        if (!signal.aborted) setFailed(true);
      })
      .finally(() => {
        if (pending.current?.controller === controller)
          pending.current = undefined;
      });
    pending.current = { connection, details, promise, controller };
    return promise;
  }, [connection, details]);

  useEffect(() => {
    if (!connection) setSnapshot(undefined);
    return () => {
      pending.current?.controller.abort();
      pending.current = undefined;
    };
  }, [connection]);
  useEffect(() => {
    if (!connection) return;
    if (details || snapshot?.connection !== connection) void refresh();
    window.addEventListener(usageEvent, refresh);
    return () => window.removeEventListener(usageEvent, refresh);
  }, [connection, details, refresh]);

  const current = snapshot?.connection === connection ? snapshot : undefined;
  return {
    usage: current?.usage,
    hasHistory: current?.details,
    failed,
    refresh,
  };
}

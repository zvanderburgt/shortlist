import { useCallback, useEffect, useState } from "react";
import type { HealthResponse, HealthState } from "../types/api";

const POLL_INTERVAL_MS = 30_000;

export function useHealth(): { health: HealthState; refresh: () => void } {
  const [health, setHealth] = useState<HealthState>({ kind: "loading" });

  const checkHealth = useCallback(async () => {
    const controller = new AbortController();
    const timer = window.setTimeout(() => controller.abort(), 5000);
    try {
      const response = await fetch("/api/healthz", {
        signal: controller.signal,
        headers: { Accept: "application/json" },
      });
      const data = (await response.json()) as HealthResponse;
      const checkedAt = new Date();
      if (response.ok && data.status === "ok" && data.database === "ok") {
        setHealth({ kind: "ok", data, checkedAt });
      } else {
        setHealth({ kind: "degraded", data, checkedAt });
      }
    } catch (err) {
      const message = err instanceof Error ? err.message : "Unable to reach API";
      setHealth({ kind: "offline", error: message, checkedAt: new Date() });
    } finally {
      window.clearTimeout(timer);
    }
  }, []);

  useEffect(() => {
    void checkHealth();
    const id = window.setInterval(() => {
      void checkHealth();
    }, POLL_INTERVAL_MS);
    return () => window.clearInterval(id);
  }, [checkHealth]);

  return { health, refresh: () => void checkHealth() };
}

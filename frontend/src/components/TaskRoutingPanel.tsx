"use client";

import { useCallback, useEffect, useState } from "react";
import {
  type ProviderInfo,
  type TaskRouteInfo,
  getTaskRouting,
  resetTaskRoute,
  setTaskRoute,
} from "@/lib/providers";

interface Props {
  providers: ProviderInfo[];
}

export default function TaskRoutingPanel({ providers }: Props) {
  const [routes, setRoutes] = useState<TaskRouteInfo[]>([]);
  const [drafts, setDrafts] = useState<Record<string, { provider_id: string; model: string }>>({});
  const [busyTask, setBusyTask] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const data = await getTaskRouting();
      setRoutes(data.routes);
      const nextDrafts: Record<string, { provider_id: string; model: string }> = {};
      for (const r of data.routes) {
        nextDrafts[r.task_type] = { provider_id: r.provider_id, model: r.model };
      }
      setDrafts(nextDrafts);
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to load task routing.");
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const handleSave = async (taskType: string) => {
    const draft = drafts[taskType];
    if (!draft) return;
    setBusyTask(taskType);
    setError(null);
    setMessage(null);
    try {
      await setTaskRoute(taskType, draft);
      setMessage(`Updated '${taskType}' route to ${draft.provider_id} / ${draft.model}.`);
      await load();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to save route.");
    } finally {
      setBusyTask(null);
    }
  };

  const handleReset = async (taskType: string) => {
    setBusyTask(taskType);
    setError(null);
    setMessage(null);
    try {
      await resetTaskRoute(taskType);
      setMessage(`Reset '${taskType}' to active default provider.`);
      await load();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to reset route.");
    } finally {
      setBusyTask(null);
    }
  };

  const enabledProviders = providers.filter((p) => p.enabled);

  return (
    <section className="card p-5 space-y-4">
      <div>
        <h2 className="text-sm font-semibold text-[var(--text-primary)]">
          Task-Based Provider Switching &amp; Counters
        </h2>
        <p className="text-xs text-[var(--text-muted)]">
          Route each type of work (chat, coding, research, vision, reasoning, swarm, OS) to its own provider and model with live call counters.
        </p>
      </div>
      {error && (
        <div role="alert" className="text-xs text-[var(--error)]">
          {error}
        </div>
      )}
      {message && (
        <div aria-live="polite" className="text-xs text-[var(--success)]">
          {message}
        </div>
      )}
      <div className="space-y-3">
        {routes.map((route) => {
          const draft = drafts[route.task_type] ?? {
            provider_id: route.provider_id,
            model: route.model,
          };
          const busy = busyTask === route.task_type;
          return (
            <div
              key={route.task_type}
              className="grid grid-cols-1 md:grid-cols-12 gap-2 items-center border border-[var(--border)] rounded-lg p-3"
            >
              <div className="md:col-span-3">
                <div className="flex items-center gap-2">
                  <span className="font-mono text-xs font-bold uppercase text-[var(--accent)]">
                    {route.task_type}
                  </span>
                  <span className="badge">{route.calls} calls</span>
                </div>
                <p className="text-[11px] text-[var(--text-muted)]">{route.description}</p>
              </div>
              <div className="md:col-span-3">
                <select
                  aria-label={`Provider for ${route.task_type}`}
                  value={draft.provider_id}
                  onChange={(e) => {
                    const nextId = e.target.value;
                    const match = enabledProviders.find((p) => p.id === nextId);
                    setDrafts((prev) => ({
                      ...prev,
                      [route.task_type]: {
                        provider_id: nextId,
                        model: match?.default_model ?? draft.model,
                      },
                    }));
                  }}
                  className="w-full px-2.5 py-1.5 rounded-lg bg-[var(--bg-primary)] border border-[var(--border)] text-xs"
                >
                  {enabledProviders.map((p) => (
                    <option key={p.id} value={p.id}>
                      {p.name} ({p.id})
                    </option>
                  ))}
                </select>
              </div>
              <div className="md:col-span-3">
                <input
                  aria-label={`Model for ${route.task_type}`}
                  value={draft.model}
                  onChange={(e) =>
                    setDrafts((prev) => ({
                      ...prev,
                      [route.task_type]: { ...draft, model: e.target.value },
                    }))
                  }
                  className="w-full px-2.5 py-1.5 rounded-lg bg-[var(--bg-primary)] border border-[var(--border)] text-xs font-mono"
                />
              </div>
              <div className="md:col-span-3 flex gap-2 justify-end">
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => handleSave(route.task_type)}
                  className="btn-primary text-xs px-3 py-1.5"
                >
                  Save
                </button>
                {route.is_custom && (
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => handleReset(route.task_type)}
                    className="btn-secondary text-xs px-3 py-1.5"
                  >
                    Reset
                  </button>
                )}
              </div>
            </div>
          );
        })}
      </div>
    </section>
  );
}

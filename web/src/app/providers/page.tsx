"use client";

import { useCallback, useEffect, useState } from "react";
import PageHeader from "@/components/PageHeader";
import {
    listProviders,
    switchActiveProvider,
    testProvider,
    upsertProvider,
    type ProviderInfo,
    type ProviderTestResult,
    type ProviderType,
} from "@/lib/providers";

export default function ProvidersPage() {
    const [providers, setProviders] = useState<ProviderInfo[]>([]);
    const [activeId, setActiveId] = useState<string>("");
    const [activeModel, setActiveModel] = useState<string>("");
    const [loading, setLoading] = useState(true);
    const [error, setError] = useState<string | null>(null);
    const [notice, setNotice] = useState<string | null>(null);
    const [testResults, setTestResults] = useState<Record<string, ProviderTestResult>>({});
    const [busyId, setBusyId] = useState<string | null>(null);

    // Add / Update form state
    const [formId, setFormId] = useState("openrouter");
    const [formName, setFormName] = useState("OpenRouter");
    const [formType, setFormType] = useState<ProviderType>("openai_compat");
    const [formBaseUrl, setFormBaseUrl] = useState("https://openrouter.ai/api/v1");
    const [formModel, setFormModel] = useState("openai/gpt-4o-mini");
    const [formApiKey, setFormApiKey] = useState("");
    const [saving, setSaving] = useState(false);

    const refresh = useCallback(async () => {
        setLoading(true);
        setError(null);
        try {
            const data = await listProviders();
            setProviders(data.providers);
            setActiveId(data.active.provider_id);
            setActiveModel(data.active.model);
        } catch (err) {
            setError(err instanceof Error ? err.message : "Failed to load providers");
        } finally {
            setLoading(false);
        }
    }, []);

    useEffect(() => {
        void refresh();
    }, [refresh]);

    const handleTest = async (id: string) => {
        setBusyId(id);
        setError(null);
        try {
            const res = await testProvider(id);
            setTestResults((prev) => ({ ...prev, [id]: res }));
        } catch (err) {
            setError(err instanceof Error ? err.message : "Provider test failed");
        } finally {
            setBusyId(null);
        }
    };

    const handleActivate = async (provider: ProviderInfo) => {
        setBusyId(provider.id);
        setError(null);
        setNotice(null);
        try {
            const active = await switchActiveProvider(provider.id, provider.default_model);
            setActiveId(active.provider_id);
            setActiveModel(active.model);
            setNotice(`Switched active provider to ${provider.name} (${active.model}).`);
            await refresh();
        } catch (err) {
            setError(err instanceof Error ? err.message : "Failed to switch provider");
        } finally {
            setBusyId(null);
        }
    };

    const handleSave = async (e: React.FormEvent) => {
        e.preventDefault();
        setSaving(true);
        setError(null);
        setNotice(null);
        try {
            await upsertProvider(formId.trim(), {
                name: formName.trim(),
                type: formType,
                base_url: formBaseUrl.trim(),
                default_model: formModel.trim(),
                api_key: formApiKey.trim() || null,
                enabled: true,
            });
            setFormApiKey("");
            setNotice(`Saved provider "${formName.trim()}".`);
            await refresh();
        } catch (err) {
            setError(err instanceof Error ? err.message : "Failed to save provider");
        } finally {
            setSaving(false);
        }
    };

    return (
        <div className="flex flex-col h-full bg-[var(--bg-primary)] text-[var(--text-primary)] overflow-y-auto">
            <PageHeader
                icon="⚡"
                title="AI Providers"
                subtitle={`Active: ${activeId || "—"} (${activeModel || "—"})`}
            />

            <div className="max-w-4xl w-full mx-auto p-6 space-y-6">
                {error && (
                    <div className="rounded-lg border border-[var(--error)] bg-[var(--error)]/10 px-4 py-3 text-sm text-[var(--error)]">
                        {error}
                    </div>
                )}
                {notice && (
                    <div className="rounded-lg border border-[var(--success)] bg-[var(--success)]/10 px-4 py-3 text-sm text-[var(--success)]">
                        {notice}
                    </div>
                )}

                <section className="space-y-3">
                    <h2 className="text-sm font-semibold text-[var(--text-secondary)] uppercase tracking-wider">
                        Configured Providers
                    </h2>
                    {loading ? (
                        <p className="text-sm text-[var(--text-muted)]">Loading providers…</p>
                    ) : (
                        <div className="grid gap-3">
                            {providers.map((p) => {
                                const t = testResults[p.id];
                                return (
                                    <div
                                        key={p.id}
                                        className={`rounded-xl border p-4 flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4 bg-[var(--bg-secondary)] ${
                                            p.active
                                                ? "border-[var(--accent)]"
                                                : "border-[var(--border)]"
                                        }`}
                                    >
                                        <div className="min-w-0 space-y-1">
                                            <div className="flex items-center gap-2 flex-wrap">
                                                <span className="font-semibold text-[var(--text-primary)]">
                                                    {p.name}
                                                </span>
                                                <span className="text-xs px-2 py-0.5 rounded bg-[var(--bg-card)] text-[var(--text-muted)]">
                                                    {p.type}
                                                </span>
                                                {p.active && (
                                                    <span className="text-xs px-2 py-0.5 rounded bg-[var(--accent-muted)] text-[var(--accent)]">
                                                        Active
                                                    </span>
                                                )}
                                                {p.has_api_key && (
                                                    <span className="text-xs px-2 py-0.5 rounded bg-[var(--bg-card)] text-[var(--success)]">
                                                        Key saved
                                                    </span>
                                                )}
                                            </div>
                                            <p className="text-xs text-[var(--text-muted)] truncate">
                                                {p.base_url} · {p.default_model}
                                            </p>
                                            {t && (
                                                <p
                                                    className={`text-xs ${
                                                        t.ok
                                                            ? "text-[var(--success)]"
                                                            : "text-[var(--error)]"
                                                    }`}
                                                >
                                                    {t.ok
                                                        ? `Reachable (${t.latency_ms} ms)`
                                                        : `Error: ${t.error ?? `HTTP ${t.status_code}`}`}
                                                </p>
                                            )}
                                        </div>

                                        <div className="flex items-center gap-2 shrink-0">
                                            <button
                                                type="button"
                                                disabled={busyId === p.id}
                                                onClick={() => void handleTest(p.id)}
                                                className="px-3 py-1.5 rounded-lg text-xs font-medium border border-[var(--border)] hover:bg-[var(--bg-card)] disabled:opacity-50"
                                            >
                                                Test
                                            </button>
                                            <button
                                                type="button"
                                                disabled={p.active || !p.enabled || busyId === p.id}
                                                onClick={() => void handleActivate(p)}
                                                className="px-3 py-1.5 rounded-lg text-xs font-medium bg-[var(--accent)] text-white hover:opacity-90 disabled:opacity-40"
                                            >
                                                {p.active ? "Selected" : "Use Provider"}
                                            </button>
                                        </div>
                                    </div>
                                );
                            })}
                        </div>
                    )}
                </section>

                <section className="rounded-xl border border-[var(--border)] bg-[var(--bg-secondary)] p-5 space-y-4">
                    <h2 className="text-sm font-semibold text-[var(--text-secondary)] uppercase tracking-wider">
                        Add / Update Provider
                    </h2>
                    <div className="flex flex-wrap gap-2">
                        {[
                            { id: "openrouter", name: "OpenRouter", type: "openai_compat" as ProviderType, base_url: "https://openrouter.ai/api/v1", model: "openai/gpt-4o-mini" },
                            { id: "nvidia", name: "NVIDIA NIM", type: "openai_compat" as ProviderType, base_url: "https://integrate.api.nvidia.com/v1", model: "meta/llama-3.1-70b-instruct" },
                            { id: "opencode", name: "OpenCode", type: "openai_compat" as ProviderType, base_url: "https://opencode.ai/zen/v1", model: "gpt-4o-mini" },
                            { id: "groq", name: "Groq", type: "openai_compat" as ProviderType, base_url: "https://api.groq.com/openai/v1", model: "llama-3.3-70b-versatile" },
                            { id: "together", name: "Together AI", type: "openai_compat" as ProviderType, base_url: "https://api.together.xyz/v1", model: "meta-llama/Llama-3.3-70B-Instruct-Turbo" },
                            { id: "deepseek", name: "DeepSeek", type: "openai_compat" as ProviderType, base_url: "https://api.deepseek.com/v1", model: "deepseek-chat" },
                            { id: "mistral", name: "Mistral AI", type: "openai_compat" as ProviderType, base_url: "https://api.mistral.ai/v1", model: "mistral-small-latest" },
                            { id: "lmstudio", name: "LM Studio (Local)", type: "openai_compat" as ProviderType, base_url: "http://localhost:1234/v1", model: "local-model" },
                        ].map((preset) => (
                            <button
                                key={preset.id}
                                type="button"
                                onClick={() => {
                                    setFormId(preset.id);
                                    setFormName(preset.name);
                                    setFormType(preset.type);
                                    setFormBaseUrl(preset.base_url);
                                    setFormModel(preset.model);
                                }}
                                className="px-2.5 py-1 rounded-md text-xs border border-[var(--border)] bg-[var(--bg-primary)] hover:border-[var(--accent)] hover:text-[var(--accent)] transition-colors"
                            >
                                {preset.name}
                            </button>
                        ))}
                    </div>
                    <form onSubmit={handleSave} className="grid sm:grid-cols-2 gap-4">
                        <label className="text-xs space-y-1">
                            <span className="text-[var(--text-muted)]">Provider ID</span>
                            <input
                                value={formId}
                                onChange={(e) => setFormId(e.target.value)}
                                required
                                className="w-full px-3 py-2 rounded-lg bg-[var(--bg-primary)] border border-[var(--border)] text-sm"
                            />
                        </label>
                        <label className="text-xs space-y-1">
                            <span className="text-[var(--text-muted)]">Display Name</span>
                            <input
                                value={formName}
                                onChange={(e) => setFormName(e.target.value)}
                                required
                                className="w-full px-3 py-2 rounded-lg bg-[var(--bg-primary)] border border-[var(--border)] text-sm"
                            />
                        </label>
                        <label className="text-xs space-y-1">
                            <span className="text-[var(--text-muted)]">Adapter Type</span>
                            <select
                                value={formType}
                                onChange={(e) => setFormType(e.target.value as ProviderType)}
                                className="w-full px-3 py-2 rounded-lg bg-[var(--bg-primary)] border border-[var(--border)] text-sm"
                            >
                                <option value="ollama">Ollama (Local)</option>
                                <option value="openai_compat">OpenAI-Compatible</option>
                                <option value="anthropic">Anthropic Claude</option>
                                <option value="gemini">Google Gemini</option>
                            </select>
                        </label>
                        <label className="text-xs space-y-1">
                            <span className="text-[var(--text-muted)]">Default Model</span>
                            <input
                                value={formModel}
                                onChange={(e) => setFormModel(e.target.value)}
                                required
                                className="w-full px-3 py-2 rounded-lg bg-[var(--bg-primary)] border border-[var(--border)] text-sm"
                            />
                        </label>
                        <label className="text-xs space-y-1 sm:col-span-2">
                            <span className="text-[var(--text-muted)]">Base URL</span>
                            <input
                                value={formBaseUrl}
                                onChange={(e) => setFormBaseUrl(e.target.value)}
                                required
                                className="w-full px-3 py-2 rounded-lg bg-[var(--bg-primary)] border border-[var(--border)] text-sm"
                            />
                        </label>
                        <label className="text-xs space-y-1 sm:col-span-2">
                            <span className="text-[var(--text-muted)]">
                                API Key (optional; leave blank to keep existing)
                            </span>
                            <input
                                type="password"
                                value={formApiKey}
                                onChange={(e) => setFormApiKey(e.target.value)}
                                placeholder="sk-..."
                                className="w-full px-3 py-2 rounded-lg bg-[var(--bg-primary)] border border-[var(--border)] text-sm"
                            />
                        </label>
                        <div className="sm:col-span-2 flex justify-end">
                            <button
                                type="submit"
                                disabled={saving}
                                className="px-4 py-2 rounded-lg text-sm font-medium bg-[var(--accent)] text-white hover:opacity-90 disabled:opacity-50"
                            >
                                {saving ? "Saving…" : "Save Provider"}
                            </button>
                        </div>
                    </form>
                </section>
            </div>
        </div>
    );
}

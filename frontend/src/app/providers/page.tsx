"use client";

import { useCallback, useEffect, useState } from "react";
import PageHeader from "@/components/PageHeader";
import TaskRoutingPanel from "@/components/TaskRoutingPanel";
import {
    deleteProvider,
    listProviders,
    switchActiveProvider,
    testProvider,
    upsertProvider,
    type ProviderInfo,
    type ProviderTestResult,
    type ProviderType,
} from "@/lib/providers";

const BUILTIN_IDS = new Set([
    "ollama",
    "openai",
    "anthropic",
    "gemini",
    "openrouter",
    "nvidia",
    "opencode",
    "groq",
    "together",
    "deepseek",
    "mistral",
    "lmstudio",
]);

const PRESETS: Array<{
    id: string;
    name: string;
    type: ProviderType;
    base_url: string;
    model: string;
}> = [
    { id: "ollama", name: "Ollama (Local)", type: "ollama", base_url: "http://127.0.0.1:11434", model: "qwen3.5:4b" },
    { id: "openai", name: "OpenAI", type: "openai_compat", base_url: "https://api.openai.com/v1", model: "gpt-4o-mini" },
    { id: "anthropic", name: "Anthropic Claude", type: "anthropic", base_url: "https://api.anthropic.com/v1", model: "claude-3-5-sonnet-latest" },
    { id: "gemini", name: "Google Gemini", type: "gemini", base_url: "https://generativelanguage.googleapis.com/v1beta", model: "gemini-2.0-flash" },
    { id: "openrouter", name: "OpenRouter", type: "openai_compat", base_url: "https://openrouter.ai/api/v1", model: "openai/gpt-4o-mini" },
    { id: "nvidia", name: "NVIDIA NIM", type: "openai_compat", base_url: "https://integrate.api.nvidia.com/v1", model: "meta/llama-3.1-70b-instruct" },
    { id: "opencode", name: "OpenCode", type: "openai_compat", base_url: "https://opencode.ai/zen/v1", model: "gpt-4o-mini" },
    { id: "groq", name: "Groq", type: "openai_compat", base_url: "https://api.groq.com/openai/v1", model: "llama-3.3-70b-versatile" },
    { id: "together", name: "Together AI", type: "openai_compat", base_url: "https://api.together.xyz/v1", model: "meta-llama/Llama-3.3-70B-Instruct-Turbo" },
    { id: "deepseek", name: "DeepSeek", type: "openai_compat", base_url: "https://api.deepseek.com/v1", model: "deepseek-chat" },
    { id: "mistral", name: "Mistral AI", type: "openai_compat", base_url: "https://api.mistral.ai/v1", model: "mistral-small-latest" },
    { id: "lmstudio", name: "LM Studio (Local)", type: "openai_compat", base_url: "http://localhost:1234/v1", model: "local-model" },
];

export default function ProvidersPage() {
    const [providers, setProviders] = useState<ProviderInfo[]>([]);
    const [activeId, setActiveId] = useState<string>("");
    const [activeModel, setActiveModel] = useState<string>("");
    const [loading, setLoading] = useState(true);
    const [error, setError] = useState<string | null>(null);
    const [notice, setNotice] = useState<string | null>(null);
    const [testResults, setTestResults] = useState<Record<string, ProviderTestResult>>({});
    const [busyIds, setBusyIds] = useState<Record<string, boolean>>({});

    // Add / Update form state
    const [formId, setFormId] = useState("openrouter");
    const [formName, setFormName] = useState("OpenRouter");
    const [formType, setFormType] = useState<ProviderType>("openai_compat");
    const [formBaseUrl, setFormBaseUrl] = useState("https://openrouter.ai/api/v1");
    const [formModel, setFormModel] = useState("openai/gpt-4o-mini");
    const [formApiKey, setFormApiKey] = useState("");
    const [formEnabled, setFormEnabled] = useState(true);
    const [saving, setSaving] = useState(false);

    const setCardBusy = (id: string, busy: boolean) => {
        setBusyIds((prev) => ({ ...prev, [id]: busy }));
    };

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
        setCardBusy(id, true);
        setError(null);
        setNotice(null);
        setTestResults((prev) => {
            const next = { ...prev };
            delete next[id];
            return next;
        });
        try {
            const res = await testProvider(id);
            setTestResults((prev) => ({ ...prev, [id]: res }));
        } catch (err) {
            setError(err instanceof Error ? err.message : "Provider test failed");
        } finally {
            setCardBusy(id, false);
        }
    };

    const handleActivate = async (provider: ProviderInfo) => {
        setCardBusy(provider.id, true);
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
            setCardBusy(provider.id, false);
        }
    };

    const handleToggleEnabled = async (provider: ProviderInfo) => {
        setCardBusy(provider.id, true);
        setError(null);
        setNotice(null);
        try {
            await upsertProvider(provider.id, {
                name: provider.name,
                type: provider.type,
                base_url: provider.base_url,
                default_model: provider.default_model,
                enabled: !provider.enabled,
            });
            setNotice(`${provider.name} ${!provider.enabled ? "enabled" : "disabled"}.`);
            await refresh();
        } catch (err) {
            setError(err instanceof Error ? err.message : "Failed to update provider");
        } finally {
            setCardBusy(provider.id, false);
        }
    };

    const handleEdit = (provider: ProviderInfo) => {
        setFormId(provider.id);
        setFormName(provider.name);
        setFormType(provider.type);
        setFormBaseUrl(provider.base_url);
        setFormModel(provider.default_model);
        setFormEnabled(provider.enabled);
        setFormApiKey("");
        document.getElementById("provider-form-section")?.scrollIntoView({ behavior: "smooth" });
    };

    const handleDelete = async (provider: ProviderInfo) => {
        if (!window.confirm(`Delete custom provider "${provider.name}"?`)) return;
        setCardBusy(provider.id, true);
        setError(null);
        setNotice(null);
        try {
            await deleteProvider(provider.id);
            setNotice(`Deleted provider "${provider.name}".`);
            await refresh();
        } catch (err) {
            setError(err instanceof Error ? err.message : "Failed to delete provider");
        } finally {
            setCardBusy(provider.id, false);
        }
    };

    const handleSave = async (e: React.FormEvent) => {
        e.preventDefault();
        const trimmedId = formId.trim();
        const trimmedName = formName.trim();
        const trimmedUrl = formBaseUrl.trim();
        const trimmedModel = formModel.trim();
        if (!trimmedId || !trimmedName || !trimmedUrl || !trimmedModel) {
            setError("All required provider fields must be non-empty.");
            return;
        }
        setSaving(true);
        setError(null);
        setNotice(null);
        try {
            await upsertProvider(trimmedId, {
                name: trimmedName,
                type: formType,
                base_url: trimmedUrl,
                default_model: trimmedModel,
                api_key: formApiKey.trim() || null,
                enabled: formEnabled,
            });
            setFormApiKey("");
            setNotice(`Saved provider "${trimmedName}".`);
            await refresh();
        } catch (err) {
            setError(err instanceof Error ? err.message : "Failed to save provider");
        } finally {
            setSaving(false);
        }
    };

    const editingExisting = providers.find((p) => p.id === formId.trim());

    return (
        <div className="flex flex-col h-full bg-[var(--bg-primary)] text-[var(--text-primary)] overflow-y-auto">
            <PageHeader
                icon="⚡"
                title="AI Providers"
                subtitle={`Active: ${activeId || "—"} (${activeModel || "—"})`}
            />

            <div className="max-w-4xl w-full mx-auto p-6 space-y-6">
                {error && (
                    <div
                        role="alert"
                        className="rounded-lg border border-[var(--error)] bg-[var(--error)]/10 px-4 py-3 text-sm text-[var(--error)]"
                    >
                        {error}
                    </div>
                )}
                {notice && (
                    <div
                        role="status"
                        aria-live="polite"
                        className="rounded-lg border border-[var(--success)] bg-[var(--success)]/10 px-4 py-3 text-sm text-[var(--success)]"
                    >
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
                                const isBusy = Boolean(busyIds[p.id]);
                                const isCustom = !BUILTIN_IDS.has(p.id);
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
                                                {!p.enabled && (
                                                    <span className="text-xs px-2 py-0.5 rounded bg-[var(--bg-card)] text-[var(--text-muted)]">
                                                        Disabled
                                                    </span>
                                                )}
                                                {p.has_api_key ? (
                                                    <span className="text-xs px-2 py-0.5 rounded bg-[var(--bg-card)] text-[var(--success)]">
                                                        Key saved
                                                    </span>
                                                ) : (
                                                    p.type !== "ollama" &&
                                                    !p.base_url.includes("localhost") &&
                                                    !p.base_url.includes("127.0.0.1") && (
                                                        <span className="text-xs px-2 py-0.5 rounded bg-[var(--bg-card)] text-[var(--warning)]">
                                                            Key missing
                                                        </span>
                                                    )
                                                )}
                                            </div>
                                            <p className="text-xs text-[var(--text-muted)] truncate">
                                                {p.base_url} · {p.default_model}
                                            </p>
                                            {t && (
                                                <p
                                                    aria-live="polite"
                                                    className={`text-xs ${
                                                        t.ok
                                                            ? "text-[var(--success)]"
                                                            : "text-[var(--error)]"
                                                    }`}
                                                >
                                                    {t.ok
                                                        ? `Reachable (${t.latency_ms} ms)`
                                                        : `Error: ${t.error ?? (t.status_code !== null ? `HTTP ${t.status_code}` : "unreachable")} (${t.latency_ms} ms)`}
                                                </p>
                                            )}
                                        </div>

                                        <div className="flex items-center gap-2 shrink-0 flex-wrap">
                                            <button
                                                type="button"
                                                aria-label={`Edit ${p.name}`}
                                                disabled={isBusy}
                                                onClick={() => handleEdit(p)}
                                                className="px-2.5 py-1.5 rounded-lg text-xs font-medium border border-[var(--border)] hover:bg-[var(--bg-card)] disabled:opacity-50"
                                            >
                                                Edit
                                            </button>
                                            <button
                                                type="button"
                                                aria-label={`${p.enabled ? "Disable" : "Enable"} ${p.name}`}
                                                disabled={isBusy || p.active}
                                                onClick={() => void handleToggleEnabled(p)}
                                                className="px-2.5 py-1.5 rounded-lg text-xs font-medium border border-[var(--border)] hover:bg-[var(--bg-card)] disabled:opacity-40"
                                            >
                                                {p.enabled ? "Disable" : "Enable"}
                                            </button>
                                            <button
                                                type="button"
                                                aria-label={`Test ${p.name}`}
                                                disabled={isBusy}
                                                onClick={() => void handleTest(p.id)}
                                                className="px-2.5 py-1.5 rounded-lg text-xs font-medium border border-[var(--border)] hover:bg-[var(--bg-card)] disabled:opacity-50"
                                            >
                                                {isBusy ? "Working…" : "Test"}
                                            </button>
                                            {isCustom && !p.active && (
                                                <button
                                                    type="button"
                                                    aria-label={`Delete ${p.name}`}
                                                    disabled={isBusy}
                                                    onClick={() => void handleDelete(p)}
                                                    className="px-2.5 py-1.5 rounded-lg text-xs font-medium border border-[var(--error)]/40 text-[var(--error)] hover:bg-[var(--error)]/10 disabled:opacity-50"
                                                >
                                                    Delete
                                                </button>
                                            )}
                                            <button
                                                type="button"
                                                aria-label={`Use ${p.name}`}
                                                disabled={p.active || !p.enabled || isBusy}
                                                onClick={() => void handleActivate(p)}
                                                className="btn-primary px-3 py-1.5 rounded-lg text-xs font-medium disabled:opacity-40"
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

                <section
                    id="provider-form-section"
                    className="rounded-xl border border-[var(--border)] bg-[var(--bg-secondary)] p-5 space-y-4"
                >
                    <h2 className="text-sm font-semibold text-[var(--text-secondary)] uppercase tracking-wider">
                        Add / Update Provider
                    </h2>
                    <div className="flex flex-wrap gap-2">
                        {PRESETS.map((preset) => (
                            <button
                                key={preset.id}
                                type="button"
                                onClick={() => {
                                    setFormId(preset.id);
                                    setFormName(preset.name);
                                    setFormType(preset.type);
                                    setFormBaseUrl(preset.base_url);
                                    setFormModel(preset.model);
                                    setFormEnabled(true);
                                    setFormApiKey("");
                                }}
                                className="px-2.5 py-1 rounded-md text-xs border border-[var(--border)] bg-[var(--bg-primary)] hover:border-[var(--accent)] hover:text-[var(--accent)] transition-colors"
                            >
                                {preset.name}
                            </button>
                        ))}
                    </div>
                    <form onSubmit={handleSave} className="grid sm:grid-cols-2 gap-4">
                        <div className="text-xs space-y-1">
                            <label htmlFor="provider-id" className="block text-[var(--text-muted)]">
                                Provider ID
                            </label>
                            <input
                                id="provider-id"
                                value={formId}
                                onChange={(e) => setFormId(e.target.value)}
                                required
                                maxLength={64}
                                pattern="^[a-zA-Z0-9_-]+$"
                                className="w-full px-3 py-2 rounded-lg bg-[var(--bg-primary)] border border-[var(--border)] text-sm"
                            />
                        </div>
                        <div className="text-xs space-y-1">
                            <label htmlFor="provider-name" className="block text-[var(--text-muted)]">
                                Display Name
                            </label>
                            <input
                                id="provider-name"
                                value={formName}
                                onChange={(e) => setFormName(e.target.value)}
                                required
                                maxLength={120}
                                className="w-full px-3 py-2 rounded-lg bg-[var(--bg-primary)] border border-[var(--border)] text-sm"
                            />
                        </div>
                        <div className="text-xs space-y-1">
                            <label htmlFor="provider-type" className="block text-[var(--text-muted)]">
                                Adapter Type
                            </label>
                            <select
                                id="provider-type"
                                value={formType}
                                onChange={(e) => setFormType(e.target.value as ProviderType)}
                                className="w-full px-3 py-2 rounded-lg bg-[var(--bg-primary)] border border-[var(--border)] text-sm"
                            >
                                <option value="ollama">Ollama (Local)</option>
                                <option value="openai_compat">OpenAI-Compatible</option>
                                <option value="anthropic">Anthropic Claude</option>
                                <option value="gemini">Google Gemini</option>
                            </select>
                        </div>
                        <div className="text-xs space-y-1">
                            <label htmlFor="provider-model" className="block text-[var(--text-muted)]">
                                Default Model
                            </label>
                            <input
                                id="provider-model"
                                value={formModel}
                                onChange={(e) => setFormModel(e.target.value)}
                                required
                                className="w-full px-3 py-2 rounded-lg bg-[var(--bg-primary)] border border-[var(--border)] text-sm"
                            />
                        </div>
                        <div className="text-xs space-y-1 sm:col-span-2">
                            <label htmlFor="provider-url" className="block text-[var(--text-muted)]">
                                Base URL
                            </label>
                            <input
                                id="provider-url"
                                type="url"
                                value={formBaseUrl}
                                onChange={(e) => setFormBaseUrl(e.target.value)}
                                required
                                className="w-full px-3 py-2 rounded-lg bg-[var(--bg-primary)] border border-[var(--border)] text-sm"
                            />
                        </div>
                        <div className="text-xs space-y-1 sm:col-span-2">
                            <label htmlFor="provider-key" className="block text-[var(--text-muted)]">
                                API Key{" "}
                                {editingExisting?.has_api_key
                                    ? "(saved — leave blank to keep existing)"
                                    : "(optional for local providers)"}
                            </label>
                            <input
                                id="provider-key"
                                type="password"
                                value={formApiKey}
                                onChange={(e) => setFormApiKey(e.target.value)}
                                placeholder="sk-..."
                                className="w-full px-3 py-2 rounded-lg bg-[var(--bg-primary)] border border-[var(--border)] text-sm"
                            />
                        </div>
                        <div className="sm:col-span-2 flex items-center justify-between">
                            <label htmlFor="provider-enabled" className="flex items-center gap-2 text-xs text-[var(--text-secondary)]">
                                <input
                                    id="provider-enabled"
                                    type="checkbox"
                                    checked={formEnabled}
                                    onChange={(e) => setFormEnabled(e.target.checked)}
                                />
                                Enabled
                            </label>
                            <button
                                type="submit"
                                disabled={saving}
                                className="btn-primary px-4 py-2 rounded-lg text-sm font-medium disabled:opacity-50"
                            >
                                {saving ? "Saving…" : "Save Provider"}
                            </button>
                        </div>
                    </form>
                </section>

                <TaskRoutingPanel providers={providers} />
            </div>
        </div>
    );
}

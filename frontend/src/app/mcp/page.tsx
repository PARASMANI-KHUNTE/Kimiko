"use client";

import { useCallback, useEffect, useState } from "react";
import PageHeader from "@/components/PageHeader";
import {
    deleteMCPServer,
    listMCPServers,
    testMCPServer,
    toggleMCPServer,
    upsertMCPServer,
    type MCPServerInfo,
    type MCPTestResult,
    type MCPTransport,
} from "@/lib/mcp";

const MCP_PRESETS: Array<{
    id: string;
    name: string;
    transport: MCPTransport;
    command?: string;
    args?: string;
    url?: string;
    description: string;
}> = [
    {
        id: "filesystem",
        name: "Filesystem",
        transport: "stdio",
        command: "npx",
        args: "-y @modelcontextprotocol/server-filesystem .",
        description: "Local filesystem access via MCP.",
    },
    {
        id: "github",
        name: "GitHub",
        transport: "stdio",
        command: "npx",
        args: "-y @modelcontextprotocol/server-github",
        description: "Issues, PRs, and repo tools (set GITHUB_PERSONAL_ACCESS_TOKEN).",
    },
    {
        id: "fetch",
        name: "Fetch",
        transport: "stdio",
        command: "uvx",
        args: "mcp-server-fetch",
        description: "Fetch and convert web pages to Markdown.",
    },
    {
        id: "postgres",
        name: "PostgreSQL",
        transport: "stdio",
        command: "npx",
        args: "-y @modelcontextprotocol/server-postgres postgresql://localhost/kimiko",
        description: "Read-only SQL inspection against PostgreSQL.",
    },
    {
        id: "remote-http",
        name: "Remote HTTP MCP",
        transport: "http",
        url: "https://mcp.example.com/mcp",
        description: "Streamable HTTP MCP server with optional auth header.",
    },
];

function parseKeyValues(raw: string): Record<string, string> {
    const out: Record<string, string> = {};
    for (const line of raw.split("\n")) {
        const trimmed = line.trim();
        if (!trimmed || !trimmed.includes("=")) continue;
        const idx = trimmed.indexOf("=");
        const k = trimmed.slice(0, idx).trim();
        const v = trimmed.slice(idx + 1).trim();
        if (k) out[k] = v;
    }
    return out;
}

export default function MCPPage() {
    const [servers, setServers] = useState<MCPServerInfo[]>([]);
    const [loading, setLoading] = useState(true);
    const [error, setError] = useState<string | null>(null);
    const [notice, setNotice] = useState<string | null>(null);
    const [testResults, setTestResults] = useState<Record<string, MCPTestResult>>({});
    const [busyIds, setBusyIds] = useState<Record<string, boolean>>({});

    // Form state
    const [formId, setFormId] = useState("filesystem");
    const [formName, setFormName] = useState("Filesystem");
    const [formTransport, setFormTransport] = useState<MCPTransport>("stdio");
    const [formUrl, setFormUrl] = useState("");
    const [formCommand, setFormCommand] = useState("npx");
    const [formArgs, setFormArgs] = useState("-y @modelcontextprotocol/server-filesystem .");
    const [formKv, setFormKv] = useState("");
    const [formDesc, setFormDesc] = useState("Local filesystem access via MCP.");
    const [formEnabled, setFormEnabled] = useState(true);
    const [saving, setSaving] = useState(false);

    const setCardBusy = (id: string, busy: boolean) =>
        setBusyIds((prev) => ({ ...prev, [id]: busy }));

    const refresh = useCallback(async () => {
        setLoading(true);
        setError(null);
        try {
            const data = await listMCPServers();
            setServers(data.servers);
        } catch (err) {
            setError(err instanceof Error ? err.message : "Failed to load MCP servers");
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
        try {
            const res = await testMCPServer(id);
            setTestResults((prev) => ({ ...prev, [id]: res }));
        } catch (err) {
            setError(err instanceof Error ? err.message : "MCP test failed");
        } finally {
            setCardBusy(id, false);
        }
    };

    const handleToggle = async (s: MCPServerInfo) => {
        setCardBusy(s.id, true);
        setError(null);
        setNotice(null);
        try {
            await toggleMCPServer(s.id, !s.enabled);
            setNotice(`${s.name} ${!s.enabled ? "enabled" : "disabled"}.`);
            await refresh();
        } catch (err) {
            setError(err instanceof Error ? err.message : "Failed to toggle MCP server");
        } finally {
            setCardBusy(s.id, false);
        }
    };

    const handleDelete = async (s: MCPServerInfo) => {
        if (!window.confirm(`Delete MCP server "${s.name}"?`)) return;
        setCardBusy(s.id, true);
        setError(null);
        setNotice(null);
        try {
            await deleteMCPServer(s.id);
            setNotice(`Deleted MCP server "${s.name}".`);
            await refresh();
        } catch (err) {
            setError(err instanceof Error ? err.message : "Failed to delete MCP server");
        } finally {
            setCardBusy(s.id, false);
        }
    };

    const handleEdit = (s: MCPServerInfo) => {
        setFormId(s.id);
        setFormName(s.name);
        setFormTransport(s.transport);
        setFormUrl(s.url ?? "");
        setFormCommand(s.command ?? "");
        setFormArgs((s.args ?? []).join(" "));
        setFormKv("");
        setFormDesc(s.description ?? "");
        setFormEnabled(s.enabled);
        document.getElementById("mcp-form-section")?.scrollIntoView({ behavior: "smooth" });
    };

    const handleSave = async (e: React.FormEvent) => {
        e.preventDefault();
        setSaving(true);
        setError(null);
        setNotice(null);
        try {
            const kv = parseKeyValues(formKv);
            const args = formArgs.trim() ? formArgs.trim().split(/\s+/) : [];
            await upsertMCPServer(formId.trim(), {
                name: formName.trim(),
                transport: formTransport,
                url: formTransport === "stdio" ? null : formUrl.trim(),
                headers: formTransport === "stdio" ? {} : kv,
                command: formTransport === "stdio" ? formCommand.trim() : null,
                args: formTransport === "stdio" ? args : [],
                env: formTransport === "stdio" ? kv : {},
                description: formDesc.trim(),
                enabled: formEnabled,
            });
            setFormKv("");
            setNotice(`Saved MCP server "${formName.trim()}".`);
            await refresh();
        } catch (err) {
            setError(err instanceof Error ? err.message : "Failed to save MCP server");
        } finally {
            setSaving(false);
        }
    };

    return (
        <div className="flex flex-col h-full bg-[var(--bg-primary)] text-[var(--text-primary)] overflow-y-auto">
            <PageHeader
                icon="🧰"
                title="MCP Servers"
                subtitle={`${servers.length} configured · ${servers.filter((s) => s.enabled).length} enabled`}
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
                        Configured MCP Servers
                    </h2>
                    {loading ? (
                        <p className="text-sm text-[var(--text-muted)]">Loading MCP servers…</p>
                    ) : servers.length === 0 ? (
                        <div className="rounded-xl border border-dashed border-[var(--border)] p-8 text-center text-sm text-[var(--text-muted)]">
                            No MCP servers added yet. Choose a preset below to add one.
                        </div>
                    ) : (
                        <div className="grid gap-3">
                            {servers.map((s) => {
                                const t = testResults[s.id];
                                const isBusy = Boolean(busyIds[s.id]);
                                return (
                                    <div
                                        key={s.id}
                                        className="rounded-xl border border-[var(--border)] p-4 flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4 bg-[var(--bg-secondary)]"
                                    >
                                        <div className="min-w-0 space-y-1">
                                            <div className="flex items-center gap-2 flex-wrap">
                                                <span className="font-semibold text-[var(--text-primary)]">
                                                    {s.name}
                                                </span>
                                                <span className="text-xs px-2 py-0.5 rounded bg-[var(--bg-card)] text-[var(--text-muted)]">
                                                    {s.transport}
                                                </span>
                                                <span
                                                    className={`text-xs px-2 py-0.5 rounded bg-[var(--bg-card)] ${
                                                        s.enabled
                                                            ? "text-[var(--success)]"
                                                            : "text-[var(--text-muted)]"
                                                    }`}
                                                >
                                                    {s.enabled ? "Enabled" : "Disabled"}
                                                </span>
                                                {(s.has_headers || s.has_env) && (
                                                    <span className="text-xs px-2 py-0.5 rounded bg-[var(--bg-card)] text-[var(--accent)]">
                                                        Secrets saved
                                                    </span>
                                                )}
                                            </div>
                                            <p className="text-xs text-[var(--text-muted)] truncate font-mono">
                                                {s.transport === "stdio"
                                                    ? `${s.command} ${(s.args ?? []).join(" ")}`
                                                    : s.url}
                                            </p>
                                            {s.description && (
                                                <p className="text-xs text-[var(--text-secondary)]">
                                                    {s.description}
                                                </p>
                                            )}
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
                                                        ? `${t.detail ?? "OK"} (${t.latency_ms} ms)`
                                                        : `Error: ${t.error ?? "failed"} (${t.latency_ms} ms)`}
                                                </p>
                                            )}
                                        </div>

                                        <div className="flex items-center gap-2 shrink-0 flex-wrap">
                                            <button
                                                type="button"
                                                aria-label={`Edit ${s.name}`}
                                                disabled={isBusy}
                                                onClick={() => handleEdit(s)}
                                                className="px-2.5 py-1.5 rounded-lg text-xs font-medium border border-[var(--border)] hover:bg-[var(--bg-card)] disabled:opacity-50"
                                            >
                                                Edit
                                            </button>
                                            <button
                                                type="button"
                                                aria-label={`${s.enabled ? "Disable" : "Enable"} ${s.name}`}
                                                disabled={isBusy}
                                                onClick={() => void handleToggle(s)}
                                                className="px-2.5 py-1.5 rounded-lg text-xs font-medium border border-[var(--border)] hover:bg-[var(--bg-card)] disabled:opacity-50"
                                            >
                                                {s.enabled ? "Disable" : "Enable"}
                                            </button>
                                            <button
                                                type="button"
                                                aria-label={`Test ${s.name}`}
                                                disabled={isBusy}
                                                onClick={() => void handleTest(s.id)}
                                                className="px-2.5 py-1.5 rounded-lg text-xs font-medium border border-[var(--border)] hover:bg-[var(--bg-card)] disabled:opacity-50"
                                            >
                                                {isBusy ? "Testing…" : "Test"}
                                            </button>
                                            <button
                                                type="button"
                                                aria-label={`Delete ${s.name}`}
                                                disabled={isBusy}
                                                onClick={() => void handleDelete(s)}
                                                className="px-2.5 py-1.5 rounded-lg text-xs font-medium border border-[var(--error)]/40 text-[var(--error)] hover:bg-[var(--error)]/10 disabled:opacity-50"
                                            >
                                                Delete
                                            </button>
                                        </div>
                                    </div>
                                );
                            })}
                        </div>
                    )}
                </section>

                <section
                    id="mcp-form-section"
                    className="rounded-xl border border-[var(--border)] bg-[var(--bg-secondary)] p-5 space-y-4"
                >
                    <h2 className="text-sm font-semibold text-[var(--text-secondary)] uppercase tracking-wider">
                        Add / Update MCP Server
                    </h2>
                    <div className="flex flex-wrap gap-2">
                        {MCP_PRESETS.map((preset) => (
                            <button
                                key={preset.id}
                                type="button"
                                onClick={() => {
                                    setFormId(preset.id);
                                    setFormName(preset.name);
                                    setFormTransport(preset.transport);
                                    setFormUrl(preset.url ?? "");
                                    setFormCommand(preset.command ?? "");
                                    setFormArgs(preset.args ?? "");
                                    setFormDesc(preset.description);
                                    setFormKv("");
                                    setFormEnabled(true);
                                }}
                                className="px-2.5 py-1 rounded-md text-xs border border-[var(--border)] bg-[var(--bg-primary)] hover:border-[var(--accent)] hover:text-[var(--accent)] transition-colors"
                            >
                                {preset.name}
                            </button>
                        ))}
                    </div>

                    <form onSubmit={handleSave} className="grid sm:grid-cols-2 gap-4">
                        <div className="text-xs space-y-1">
                            <label htmlFor="mcp-id" className="block text-[var(--text-muted)]">
                                Server ID
                            </label>
                            <input
                                id="mcp-id"
                                value={formId}
                                onChange={(e) => setFormId(e.target.value)}
                                required
                                maxLength={64}
                                pattern="^[a-zA-Z0-9_-]+$"
                                className="w-full px-3 py-2 rounded-lg bg-[var(--bg-primary)] border border-[var(--border)] text-sm"
                            />
                        </div>
                        <div className="text-xs space-y-1">
                            <label htmlFor="mcp-name" className="block text-[var(--text-muted)]">
                                Display Name
                            </label>
                            <input
                                id="mcp-name"
                                value={formName}
                                onChange={(e) => setFormName(e.target.value)}
                                required
                                maxLength={120}
                                className="w-full px-3 py-2 rounded-lg bg-[var(--bg-primary)] border border-[var(--border)] text-sm"
                            />
                        </div>
                        <div className="text-xs space-y-1">
                            <label htmlFor="mcp-transport" className="block text-[var(--text-muted)]">
                                Transport
                            </label>
                            <select
                                id="mcp-transport"
                                value={formTransport}
                                onChange={(e) => setFormTransport(e.target.value as MCPTransport)}
                                className="w-full px-3 py-2 rounded-lg bg-[var(--bg-primary)] border border-[var(--border)] text-sm"
                            >
                                <option value="stdio">stdio (Local command)</option>
                                <option value="http">http (Streamable HTTP)</option>
                                <option value="sse">sse (Server-Sent Events)</option>
                            </select>
                        </div>
                        <div className="text-xs space-y-1">
                            <label htmlFor="mcp-desc" className="block text-[var(--text-muted)]">
                                Description
                            </label>
                            <input
                                id="mcp-desc"
                                value={formDesc}
                                onChange={(e) => setFormDesc(e.target.value)}
                                className="w-full px-3 py-2 rounded-lg bg-[var(--bg-primary)] border border-[var(--border)] text-sm"
                            />
                        </div>

                        {formTransport === "stdio" ? (
                            <>
                                <div className="text-xs space-y-1">
                                    <label htmlFor="mcp-cmd" className="block text-[var(--text-muted)]">
                                        Command
                                    </label>
                                    <input
                                        id="mcp-cmd"
                                        value={formCommand}
                                        onChange={(e) => setFormCommand(e.target.value)}
                                        required
                                        placeholder="npx / uvx / python"
                                        className="w-full px-3 py-2 rounded-lg bg-[var(--bg-primary)] border border-[var(--border)] text-sm font-mono"
                                    />
                                </div>
                                <div className="text-xs space-y-1">
                                    <label htmlFor="mcp-args" className="block text-[var(--text-muted)]">
                                        Arguments (space-separated)
                                    </label>
                                    <input
                                        id="mcp-args"
                                        value={formArgs}
                                        onChange={(e) => setFormArgs(e.target.value)}
                                        placeholder="-y @modelcontextprotocol/server-github"
                                        className="w-full px-3 py-2 rounded-lg bg-[var(--bg-primary)] border border-[var(--border)] text-sm font-mono"
                                    />
                                </div>
                            </>
                        ) : (
                            <div className="text-xs space-y-1 sm:col-span-2">
                                <label htmlFor="mcp-url" className="block text-[var(--text-muted)]">
                                    Server URL
                                </label>
                                <input
                                    id="mcp-url"
                                    type="url"
                                    value={formUrl}
                                    onChange={(e) => setFormUrl(e.target.value)}
                                    required
                                    placeholder="https://mcp.example.com/mcp"
                                    className="w-full px-3 py-2 rounded-lg bg-[var(--bg-primary)] border border-[var(--border)] text-sm font-mono"
                                />
                            </div>
                        )}

                        <div className="text-xs space-y-1 sm:col-span-2">
                            <label htmlFor="mcp-kv" className="block text-[var(--text-muted)]">
                                {formTransport === "stdio"
                                    ? "Environment Variables (KEY=VALUE per line, leave blank to keep existing)"
                                    : "HTTP Headers (KEY=VALUE per line, e.g. Authorization=Bearer ...)"}
                            </label>
                            <textarea
                                id="mcp-kv"
                                rows={3}
                                value={formKv}
                                onChange={(e) => setFormKv(e.target.value)}
                                placeholder={
                                    formTransport === "stdio"
                                        ? "GITHUB_PERSONAL_ACCESS_TOKEN=ghp_..."
                                        : "Authorization=Bearer ..."
                                }
                                className="w-full px-3 py-2 rounded-lg bg-[var(--bg-primary)] border border-[var(--border)] text-sm font-mono"
                            />
                        </div>

                        <div className="sm:col-span-2 flex items-center justify-between">
                            <label
                                htmlFor="mcp-enabled"
                                className="flex items-center gap-2 text-xs text-[var(--text-secondary)]"
                            >
                                <input
                                    id="mcp-enabled"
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
                                {saving ? "Saving…" : "Save MCP Server"}
                            </button>
                        </div>
                    </form>
                </section>
            </div>
        </div>
    );
}

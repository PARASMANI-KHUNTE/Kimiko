"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
    createMemory,
    deleteDocument,
    deleteMemory,
    getFacts,
    getMemories,
    listDocuments,
    searchMemories,
    uploadDocument,
    type DocumentRecord,
    type Fact,
    type MemoryItem,
    type SemanticSearchResult,
} from "@/lib/api";
import PageHeader from "@/components/PageHeader";
import Spinner from "@/components/Spinner";

type ActiveTab = "memories" | "documents";

export default function MemoryPage() {
    const [tab, setTab] = useState<ActiveTab>("memories");
    const [facts, setFacts] = useState<Fact[]>([]);
    const [memories, setMemories] = useState<MemoryItem[]>([]);
    const [documents, setDocuments] = useState<DocumentRecord[]>([]);
    const [loading, setLoading] = useState(false);
    const [loaded, setLoaded] = useState(false);
    const [error, setError] = useState<string | null>(null);
    const [statusMsg, setStatusMsg] = useState<string | null>(null);

    // Search state
    const [query, setQuery] = useState("");
    const [searching, setSearching] = useState(false);
    const [semanticResults, setSemanticResults] = useState<SemanticSearchResult[] | null>(null);

    // Create memory form state
    const [newText, setNewText] = useState("");
    const [newType, setNewType] = useState("general");
    const [newTags, setNewTags] = useState("");
    const [newImportance, setNewImportance] = useState(0.7);
    const [creating, setCreating] = useState(false);

    // Document upload state
    const [docTags, setDocTags] = useState("");
    const [uploading, setUploading] = useState(false);
    const fileInputRef = useRef<HTMLInputElement | null>(null);

    const loadAll = useCallback(async () => {
        setLoading(true);
        setError(null);
        try {
            const [factsRes, memoriesRes, docsRes] = await Promise.allSettled([
                getFacts(),
                getMemories(),
                listDocuments(),
            ]);
            setFacts(factsRes.status === "fulfilled" ? factsRes.value : []);
            setMemories(memoriesRes.status === "fulfilled" ? memoriesRes.value : []);
            setDocuments(docsRes.status === "fulfilled" ? docsRes.value : []);

            const failures = [factsRes, memoriesRes, docsRes]
                .filter((r): r is PromiseRejectedResult => r.status === "rejected")
                .map((r) => (r.reason instanceof Error ? r.reason.message : "Load error"));
            if (failures.length > 0) {
                setError(failures.join("; "));
            }
        } finally {
            setLoaded(true);
            setLoading(false);
        }
    }, []);

    useEffect(() => {
        loadAll();
    }, [loadAll]);

    const handleSemanticSearch = async (e: React.FormEvent) => {
        e.preventDefault();
        const trimmed = query.trim();
        if (!trimmed) {
            setSemanticResults(null);
            return;
        }
        setSearching(true);
        setError(null);
        try {
            const results = await searchMemories(trimmed);
            setSemanticResults(results);
        } catch (err) {
            setError(err instanceof Error ? err.message : "Semantic search failed.");
        } finally {
            setSearching(false);
        }
    };

    const handleCreateMemory = async (e: React.FormEvent) => {
        e.preventDefault();
        const text = newText.trim();
        if (!text || creating) return;
        setCreating(true);
        setError(null);
        setStatusMsg(null);
        try {
            const tags = newTags
                .split(",")
                .map((t) => t.trim())
                .filter(Boolean);
            await createMemory({
                text,
                memory_type: newType,
                tags,
                importance: newImportance,
            });
            setNewText("");
            setNewTags("");
            setStatusMsg("Memory saved.");
            await loadAll();
        } catch (err) {
            setError(err instanceof Error ? err.message : "Could not create memory.");
        } finally {
            setCreating(false);
        }
    };

    const handleDeleteMemory = async (id: string) => {
        if (typeof window !== "undefined" && !window.confirm("Delete this persistent memory? This cannot be undone.")) {
            return;
        }
        setError(null);
        setStatusMsg(null);
        try {
            await deleteMemory(id);
            setMemories((prev) => prev.filter((m) => m.id !== id));
            setStatusMsg("Memory deleted.");
        } catch (err) {
            setError(err instanceof Error ? err.message : "Could not delete memory.");
        }
    };

    const handleUploadDocument = async (e: React.FormEvent) => {
        e.preventDefault();
        if (uploading) return;
        const file = fileInputRef.current?.files?.[0];
        if (!file) {
            setError("Please select a file to upload.");
            return;
        }
        setUploading(true);
        setError(null);
        setStatusMsg(null);
        try {
            const res = await uploadDocument(file, docTags);
            if (fileInputRef.current) fileInputRef.current.value = "";
            setDocTags("");
            setStatusMsg(
                `Indexed "${res.document_name}" (${res.chunks_indexed} chunks).`
            );
            await loadAll();
        } catch (err) {
            setError(err instanceof Error ? err.message : "Document upload failed.");
        } finally {
            setUploading(false);
        }
    };

    const handleDeleteDocument = async (documentName: string) => {
        if (typeof window !== "undefined" && !window.confirm(`Delete indexed document "${documentName}" and all its chunks?`)) {
            return;
        }
        setError(null);
        setStatusMsg(null);
        try {
            const res = await deleteDocument(documentName);
            setDocuments((prev) => prev.filter((d) => d.document_name !== documentName));
            setStatusMsg(
                `Deleted "${res.document_name}" (${res.chunks_deleted} chunks removed).`
            );
        } catch (err) {
            setError(err instanceof Error ? err.message : "Could not delete document.");
        }
    };

    const filteredFacts = useMemo(() => {
        const q = query.trim().toLowerCase();
        if (!q) return facts;
        return facts.filter(
            (f) =>
                f.fact?.toLowerCase().includes(q) ||
                f.category?.toLowerCase().includes(q)
        );
    }, [facts, query]);

    const filteredMemories = useMemo(() => {
        const q = query.trim().toLowerCase();
        if (!q) return memories;
        return memories.filter(
            (m) =>
                m.text.toLowerCase().includes(q) ||
                m.memory_type.toLowerCase().includes(q) ||
                m.tags.some((t) => t.toLowerCase().includes(q))
        );
    }, [memories, query]);

    return (
        <div className="flex flex-col h-full bg-[var(--bg-primary)] text-[var(--text-primary)]">
            <PageHeader
                icon="🧠"
                title="Memory & Knowledge Base"
                subtitle="Semantic search, persistent notes, extracted facts, and RAG documents"
                badge={
                    loaded ? (
                        <span className="badge badge-accent">
                            {memories.length + facts.length} items · {documents.length} docs
                        </span>
                    ) : undefined
                }
                actions={
                    <button
                        onClick={loadAll}
                        disabled={loading}
                        className="btn-secondary text-sm px-4 py-2"
                    >
                        {loading ? <Spinner /> : <RefreshIcon />}
                        <span className="hidden sm:inline">{loading ? "Loading…" : "Refresh"}</span>
                    </button>
                }
            />

            {/* Tabs */}
            <div className="border-b border-[var(--border)] px-4 sm:px-6 flex gap-2">
                <button
                    type="button"
                    onClick={() => setTab("memories")}
                    className={`px-4 py-2.5 text-sm font-medium border-b-2 transition-colors ${
                        tab === "memories"
                            ? "border-[var(--accent)] text-[var(--text-primary)]"
                            : "border-transparent text-[var(--text-muted)] hover:text-[var(--text-secondary)]"
                    }`}
                >
                    Memories & Facts ({memories.length + facts.length})
                </button>
                <button
                    type="button"
                    onClick={() => setTab("documents")}
                    className={`px-4 py-2.5 text-sm font-medium border-b-2 transition-colors ${
                        tab === "documents"
                            ? "border-[var(--accent)] text-[var(--text-primary)]"
                            : "border-transparent text-[var(--text-muted)] hover:text-[var(--text-secondary)]"
                    }`}
                >
                    Document Knowledge Base ({documents.length})
                </button>
            </div>

            <div className="flex-1 overflow-y-auto p-4 sm:p-6 space-y-6">
                {error && (
                    <div className="rounded-lg border border-[var(--error)]/40 bg-[var(--error)]/10 px-3 py-2.5 text-xs text-[var(--text-secondary)]">
                        {error}
                    </div>
                )}
                {statusMsg && (
                    <div className="rounded-lg border border-[var(--success)]/40 bg-[var(--success)]/10 px-3 py-2.5 text-xs text-[var(--text-secondary)]">
                        {statusMsg}
                    </div>
                )}

                {tab === "memories" ? (
                    <>
                        {/* Semantic Search Bar */}
                        <form onSubmit={handleSemanticSearch} className="flex flex-col sm:flex-row gap-3">
                            <label className="sr-only" htmlFor="memory-search">
                                Search memories semantically
                            </label>
                            <input
                                id="memory-search"
                                value={query}
                                onChange={(e) => {
                                    setQuery(e.target.value);
                                    if (!e.target.value.trim()) setSemanticResults(null);
                                }}
                                placeholder="Semantic vector search or filter facts…"
                                className="flex-1 input-modern"
                            />
                            <button
                                type="submit"
                                disabled={searching || !query.trim()}
                                className="btn-primary px-5 py-2.5 text-sm whitespace-nowrap"
                            >
                                {searching ? "Searching…" : "Semantic Search"}
                            </button>
                            {semanticResults !== null && (
                                <button
                                    type="button"
                                    onClick={() => {
                                        setQuery("");
                                        setSemanticResults(null);
                                    }}
                                    className="btn-secondary px-4 py-2.5 text-sm"
                                >
                                    Clear
                                </button>
                            )}
                        </form>

                        {/* Semantic Search Results */}
                        {semanticResults !== null && (
                            <div className="space-y-3 animate-fade-up">
                                <h3 className="text-xs font-semibold uppercase tracking-wider text-[var(--text-muted)]">
                                    Semantic Search Results ({semanticResults.length})
                                </h3>
                                {semanticResults.length === 0 ? (
                                    <p className="text-sm text-[var(--text-muted)]">
                                        No vector matches found for “{query}”.
                                    </p>
                                ) : (
                                    <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-4">
                                        {semanticResults.map((hit) => {
                                            const scorePct = Math.round((hit.score || 0) * 100);
                                            return (
                                                <div
                                                    key={hit.point_id}
                                                    className="card p-5 border-[var(--accent)]/40 space-y-2.5"
                                                >
                                                    <div className="flex items-center gap-2 flex-wrap">
                                                        <span className="badge badge-accent">
                                                            {hit.source || "semantic"}
                                                        </span>
                                                        <span className="badge">
                                                            {hit.metadata?.type || "general"}
                                                        </span>
                                                        <span className="text-xs font-mono text-[var(--accent)] ml-auto">
                                                            {scorePct}% match
                                                        </span>
                                                    </div>
                                                    <p className="text-sm text-[var(--text-secondary)] leading-relaxed">
                                                        {hit.text}
                                                    </p>
                                                    {hit.metadata?.source && (
                                                        <p className="text-xs text-[var(--text-muted)]">
                                                            Document: {hit.metadata.source}
                                                        </p>
                                                    )}
                                                </div>
                                            );
                                        })}
                                    </div>
                                )}
                            </div>
                        )}

                        {/* Add Persistent Memory */}
                        <form onSubmit={handleCreateMemory} className="card p-5 space-y-4">
                            <h3 className="text-xs font-semibold uppercase tracking-wider text-[var(--text-muted)]">
                                Add Persistent Memory
                            </h3>
                            <label htmlFor="memory-text" className="sr-only">
                                Memory text
                            </label>
                            <textarea
                                id="memory-text"
                                rows={2}
                                value={newText}
                                onChange={(e) => setNewText(e.target.value)}
                                placeholder="Store a preference, note, or context (importance >= 0.6 indexes into Qdrant)…"
                                className="w-full input-modern"
                            />
                            <div className="grid grid-cols-1 sm:grid-cols-3 gap-3 items-end">
                                <div>
                                    <label htmlFor="memory-type" className="block text-xs text-[var(--text-muted)] mb-1">
                                        Type
                                    </label>
                                    <select
                                        id="memory-type"
                                        value={newType}
                                        onChange={(e) => setNewType(e.target.value)}
                                        className="w-full input-modern"
                                    >
                                        <option value="general">general</option>
                                        <option value="preference">preference</option>
                                        <option value="fact">fact</option>
                                        <option value="interest">interest</option>
                                    </select>
                                </div>
                                <div>
                                    <label htmlFor="memory-tags" className="block text-xs text-[var(--text-muted)] mb-1">
                                        Tags (comma-separated)
                                    </label>
                                    <input
                                        id="memory-tags"
                                        value={newTags}
                                        onChange={(e) => setNewTags(e.target.value)}
                                        placeholder="work, python"
                                        className="w-full input-modern"
                                    />
                                </div>
                                <div>
                                    <label htmlFor="memory-importance" className="block text-xs text-[var(--text-muted)] mb-1">
                                        Importance ({newImportance.toFixed(1)})
                                    </label>
                                    <input
                                        id="memory-importance"
                                        type="range"
                                        min="0"
                                        max="1"
                                        step="0.1"
                                        value={newImportance}
                                        onChange={(e) => setNewImportance(parseFloat(e.target.value))}
                                        className="w-full"
                                    />
                                </div>
                            </div>
                            <div className="flex justify-end">
                                <button
                                    type="submit"
                                    disabled={creating || !newText.trim()}
                                    className="btn-primary px-5 py-2 text-sm"
                                >
                                    {creating ? "Saving…" : "Save Memory"}
                                </button>
                            </div>
                        </form>

                        {!loaded ? (
                            <SkeletonGrid />
                        ) : (
                            <>
                                {/* Persistent Memories */}
                                <div className="space-y-3">
                                    <h3 className="text-xs font-semibold uppercase tracking-wider text-[var(--text-muted)]">
                                        Persistent Memories ({filteredMemories.length})
                                    </h3>
                                    {filteredMemories.length === 0 ? (
                                        <p className="text-sm text-[var(--text-muted)]">
                                            No persistent memories saved yet.
                                        </p>
                                    ) : (
                                        <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-4">
                                            {filteredMemories.map((m) => (
                                                <div key={m.id} className="card p-5 space-y-3">
                                                    <div className="flex items-center gap-2">
                                                        <span className="badge badge-accent">
                                                            {m.memory_type}
                                                        </span>
                                                        <span className="text-xs font-mono text-[var(--text-muted)]">
                                                            imp {m.importance.toFixed(1)}
                                                        </span>
                                                        <button
                                                            type="button"
                                                            onClick={() => handleDeleteMemory(m.id)}
                                                            className="ml-auto text-xs text-[var(--error)] hover:underline"
                                                        >
                                                            Delete
                                                        </button>
                                                    </div>
                                                    <p className="text-sm text-[var(--text-secondary)] leading-relaxed">
                                                        {m.text}
                                                    </p>
                                                    {m.tags.length > 0 && (
                                                        <div className="flex flex-wrap gap-1.5">
                                                            {m.tags.map((tag) => (
                                                                <span
                                                                    key={tag}
                                                                    className="text-xs px-2 py-0.5 rounded bg-[var(--bg-elevated)] text-[var(--text-muted)]"
                                                                >
                                                                    #{tag}
                                                                </span>
                                                            ))}
                                                        </div>
                                                    )}
                                                </div>
                                            ))}
                                        </div>
                                    )}
                                </div>

                                {/* Extracted Facts */}
                                <div className="space-y-3">
                                    <h3 className="text-xs font-semibold uppercase tracking-wider text-[var(--text-muted)]">
                                        Extracted Facts ({filteredFacts.length})
                                    </h3>
                                    {filteredFacts.length === 0 ? (
                                        <p className="text-sm text-[var(--text-muted)]">
                                            No extracted facts yet.
                                        </p>
                                    ) : (
                                        <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-4">
                                            {filteredFacts.map((f, i) => (
                                                <FactCard key={f.id ?? i} fact={f} />
                                            ))}
                                        </div>
                                    )}
                                </div>
                            </>
                        )}
                    </>
                ) : (
                    /* Documents Tab */
                    <div className="space-y-6">
                        <form onSubmit={handleUploadDocument} className="card p-5 space-y-4">
                            <h3 className="text-xs font-semibold uppercase tracking-wider text-[var(--text-muted)]">
                                Upload Document to Knowledge Base
                            </h3>
                            <p className="text-xs text-[var(--text-muted)]">
                                Supported formats: PDF, Markdown (.md), and Text (.txt). Chunks are embedded and indexed into Qdrant.
                            </p>
                            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                                <div>
                                    <label htmlFor="doc-file" className="sr-only">
                                        Document file
                                    </label>
                                    <input
                                        id="doc-file"
                                        ref={fileInputRef}
                                        type="file"
                                        accept=".pdf,.md,.markdown,.txt"
                                        className="w-full input-modern text-sm"
                                    />
                                </div>
                                <div>
                                    <label htmlFor="doc-tags" className="sr-only">
                                        Document tags (comma-separated)
                                    </label>
                                    <input
                                        id="doc-tags"
                                        value={docTags}
                                        onChange={(e) => setDocTags(e.target.value)}
                                        placeholder="Optional tags (comma-separated)"
                                        className="w-full input-modern text-sm"
                                    />
                                </div>
                            </div>
                            <div className="flex justify-end">
                                <button
                                    type="submit"
                                    disabled={uploading}
                                    className="btn-primary px-5 py-2 text-sm"
                                >
                                    {uploading ? "Uploading & Indexing…" : "Upload & Index"}
                                </button>
                            </div>
                        </form>

                        <div className="space-y-3">
                            <h3 className="text-xs font-semibold uppercase tracking-wider text-[var(--text-muted)]">
                                Indexed Documents ({documents.length})
                            </h3>
                            {documents.length === 0 ? (
                                <p className="text-sm text-[var(--text-muted)]">
                                    No documents indexed yet.
                                </p>
                            ) : (
                                <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-4">
                                    {documents.map((doc) => (
                                        <div key={doc.document_name} className="card p-5 space-y-3">
                                            <div className="flex items-center gap-2">
                                                <span className="font-medium text-sm text-[var(--text-primary)] truncate">
                                                    📄 {doc.document_name}
                                                </span>
                                                <span className="badge badge-accent ml-auto shrink-0">
                                                    {doc.chunk_count} {doc.chunk_count === 1 ? "chunk" : "chunks"}
                                                </span>
                                            </div>
                                            {doc.tags.length > 0 && (
                                                <div className="flex flex-wrap gap-1.5">
                                                    {doc.tags.map((tag) => (
                                                        <span
                                                            key={tag}
                                                            className="text-xs px-2 py-0.5 rounded bg-[var(--bg-elevated)] text-[var(--text-muted)]"
                                                        >
                                                            #{tag}
                                                        </span>
                                                    ))}
                                                </div>
                                            )}
                                            <div className="flex justify-end pt-1">
                                                <button
                                                    type="button"
                                                    onClick={() => handleDeleteDocument(doc.document_name)}
                                                    className="text-xs text-[var(--error)] hover:underline"
                                                >
                                                    Delete Document
                                                </button>
                                            </div>
                                        </div>
                                    ))}
                                </div>
                            )}
                        </div>
                    </div>
                )}
            </div>
        </div>
    );
}

function FactCard({ fact }: { fact: Fact }) {
    const pct = Math.round((fact.confidence || 0) * 100);
    const tone =
        pct >= 70 ? "var(--success)" : pct >= 40 ? "var(--warning)" : "var(--error)";

    return (
        <div className="card p-5 hover:border-[var(--accent)] transition-colors duration-150 animate-fade-up">
            <div className="flex items-center gap-2 mb-3">
                <span className="badge badge-accent">{fact.category || "general"}</span>
                <span className="badge">fact_store</span>
                <span className="text-xs font-mono text-[var(--text-muted)] ml-auto">
                    {pct}%
                </span>
            </div>
            <p className="text-sm leading-relaxed text-[var(--text-secondary)] mb-3">
                {fact.fact}
            </p>
            <div
                className="h-1.5 bg-[var(--bg-elevated)] rounded-full overflow-hidden"
                role="meter"
                aria-valuenow={pct}
                aria-valuemin={0}
                aria-valuemax={100}
                aria-label="Confidence"
            >
                <div
                    className="h-full rounded-full transition-[width] duration-300"
                    style={{ width: `${pct}%`, backgroundColor: tone }}
                />
            </div>
        </div>
    );
}

function SkeletonGrid() {
    return (
        <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-4">
            {Array.from({ length: 6 }).map((_, i) => (
                <div key={i} className="card p-5">
                    <div className="skeleton h-4 w-20 mb-3" />
                    <div className="skeleton h-3 w-full mb-2" />
                    <div className="skeleton h-3 w-4/5 mb-3" />
                    <div className="skeleton h-1.5 w-full" />
                </div>
            ))}
        </div>
    );
}

function RefreshIcon() {
    return (
        <svg
            aria-hidden="true"
            className="w-4 h-4"
            fill="none"
            stroke="currentColor"
            viewBox="0 0 24 24"
            strokeWidth={2}
        >
            <path
                strokeLinecap="round"
                strokeLinejoin="round"
                d="M4 4v5h.582m15.356 2A8.001 8.001 0 004.582 9m0 0H9m11 11v-5h-.581m0 0a8.003 8.003 0 01-15.357-2m15.357 2H15"
            />
        </svg>
    );
}

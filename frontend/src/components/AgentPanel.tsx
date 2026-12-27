"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import {
    AgentStreamEvent,
    PendingApproval,
    confirmApproval,
    denyApproval,
    getPendingApproval,
    streamAgent,
} from "@/lib/api";
import MessageContent from "@/components/MessageContent";
import PageHeader from "@/components/PageHeader";

const EXAMPLES = [
    "Search the web for the latest AI news and summarize it",
    "Plan a 3-step workflow to organize my project files",
    "Check the weather and suggest what to wear",
];

interface LiveStep {
    kind: "thought" | "tool_call" | "observation";
    step?: number;
    tool?: string;
    text: string;
}

function formatApprovalSummary(pending: PendingApproval): string {
    if (pending.type === "terminal" && pending.command) {
        return `Run terminal command: ${pending.command}`;
    }
    if (pending.type === "file_write" && pending.path) {
        return `Write file: ${pending.path}`;
    }
    if (pending.type === "automation" && pending.action) {
        return `Automation action: ${pending.action}`;
    }
    return `Action: ${pending.type}`;
}

export default function AgentPanel() {
    const [goal, setGoal] = useState("");
    const [loading, setLoading] = useState(false);
    const [liveSteps, setLiveSteps] = useState<LiveStep[]>([]);
    const [answer, setAnswer] = useState<string | null>(null);
    const [error, setError] = useState<string | null>(null);
    const [pendingApproval, setPendingApproval] = useState<PendingApproval | null>(null);
    const [approvalBusy, setApprovalBusy] = useState(false);
    const [images, setImages] = useState<string[]>([]);
    const [agentSessionId, setAgentSessionId] = useState<string>("");
    const imageInputRef = useRef<HTMLInputElement | null>(null);
    const abortRef = useRef<AbortController | null>(null);
    const approvalVersionRef = useRef(0);
    const decidedIdsRef = useRef<Set<string>>(new Set());
    const approvalBusyRef = useRef(false);

    useEffect(() => {
        const key = "kimiko_agent_session_id";
        let sid = localStorage.getItem(key);
        if (!sid) {
            sid = `agent-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
            localStorage.setItem(key, sid);
        }
        setAgentSessionId(sid);
    }, []);

    const refreshApproval = useCallback(async () => {
        if (approvalBusyRef.current) return;
        const version = approvalVersionRef.current;
        const res = await getPendingApproval();
        if (version !== approvalVersionRef.current || approvalBusyRef.current) return;
        if (res.pending && decidedIdsRef.current.has(res.pending.id)) return;
        setPendingApproval(res.pending);
    }, []);

    useEffect(() => {
        void refreshApproval();
    }, [refreshApproval]);

    useEffect(() => {
        if (!loading && pendingApproval === null) return;
        const intervalMs = loading ? 1200 : 4000;
        const timer = setInterval(() => {
            if (typeof document !== "undefined" && document.hidden) return;
            void refreshApproval();
        }, intervalMs);
        return () => clearInterval(timer);
    }, [loading, pendingApproval, refreshApproval]);

    useEffect(() => {
        return () => {
            abortRef.current?.abort();
        };
    }, []);

    const handleDecision = async (approve: boolean) => {
        if (!pendingApproval || approvalBusy) return;
        const targetId = pendingApproval.id;
        approvalVersionRef.current += 1;
        approvalBusyRef.current = true;
        setApprovalBusy(true);
        try {
            if (approve) {
                await confirmApproval(targetId);
            } else {
                await denyApproval(targetId);
            }
            decidedIdsRef.current.add(targetId);
            approvalVersionRef.current += 1;
            setPendingApproval(null);
        } catch (e) {
            setError(e instanceof Error ? e.message : "Failed to submit approval decision.");
        } finally {
            approvalBusyRef.current = false;
            setApprovalBusy(false);
        }
    };

    const handleImageSelect = (e: React.ChangeEvent<HTMLInputElement>) => {
        const files = Array.from(e.target.files ?? []).slice(0, 3 - images.length);
        for (const file of files) {
            const reader = new FileReader();
            reader.onload = () => {
                if (typeof reader.result === "string") {
                    setImages((prev) => (prev.length < 3 ? [...prev, reader.result as string] : prev));
                }
            };
            reader.readAsDataURL(file);
        }
        e.target.value = "";
    };

    const run = useCallback(async (raw: string) => {
        const prompt = raw.trim();
        if (!prompt || loading) return;

        const attached = images.length > 0 ? [...images] : undefined;
        setImages([]);
        setLoading(true);
        setError(null);
        setLiveSteps([]);
        setAnswer(null);

        const controller = new AbortController();
        abortRef.current = controller;

        try {
            await streamAgent(
                prompt,
                5,
                (ev: AgentStreamEvent) => {
                    if (ev.event === "thought") {
                        setLiveSteps((prev) => [
                            ...prev,
                            { kind: "thought", step: ev.step, text: ev.data },
                        ]);
                    } else if (ev.event === "tool_call") {
                        const inputStr = ev.input ? JSON.stringify(ev.input) : "{}";
                        setLiveSteps((prev) => [
                            ...prev,
                            {
                                kind: "tool_call",
                                step: ev.step,
                                tool: ev.tool,
                                text: `${ev.tool}(${inputStr})`,
                            },
                        ]);
                        void refreshApproval();
                    } else if (ev.event === "observation") {
                        setLiveSteps((prev) => [
                            ...prev,
                            {
                                kind: "observation",
                                step: ev.step,
                                tool: ev.tool,
                                text: ev.data,
                            },
                        ]);
                    } else if (ev.event === "answer") {
                        setAnswer(ev.data);
                    }
                },
                controller.signal,
                { sessionId: agentSessionId || undefined, images: attached }
            );
        } catch (e) {
            if (!controller.signal.aborted) {
                setError(e instanceof Error ? e.message : "The agent could not complete this task.");
            }
        } finally {
            setLoading(false);
            abortRef.current = null;
            void refreshApproval();
        }
    }, [loading, refreshApproval, images, agentSessionId]);

    const handleStop = () => abortRef.current?.abort();
    const hasOutput = liveSteps.length > 0 || answer !== null;

    return (
        <div className="flex flex-col h-full bg-[var(--bg-primary)] text-[var(--text-primary)]">
            <PageHeader
                icon="🤖"
                title="Agent Task Runner"
                subtitle="Live streaming multi-step reasoning with tools"
                badge={<span className="badge badge-accent">Live SSE</span>}
            />

            <div className="flex-1 overflow-y-auto p-4 sm:p-6 space-y-6">
                {/* Input */}
                <div className="space-y-3">
                    <label
                        htmlFor="agent-goal"
                        className="text-xs font-semibold uppercase tracking-wider text-[var(--text-muted)]"
                    >
                        Goal / Objective
                    </label>
                    <div className="flex flex-col sm:flex-row gap-3">
                        <input
                            ref={imageInputRef}
                            type="file"
                            accept="image/*"
                            multiple
                            onChange={handleImageSelect}
                            className="hidden"
                        />
                        <button
                            type="button"
                            onClick={() => imageInputRef.current?.click()}
                            disabled={loading || images.length >= 3}
                            title="Attach image"
                            aria-label="Attach image"
                            className="btn-secondary px-3 py-3 whitespace-nowrap"
                        >
                            🖼️ {images.length > 0 ? `(${images.length})` : ""}
                        </button>
                        <input
                            id="agent-goal"
                            value={goal}
                            onChange={(e) => setGoal(e.target.value)}
                            onKeyDown={(e) => {
                                if (e.key === "Enter" && !e.nativeEvent.isComposing) {
                                    e.preventDefault();
                                    run(goal);
                                }
                            }}
                            placeholder="e.g. Find news about Kimiko and summarize it…"
                            className="flex-1 input-modern bg-[var(--bg-card)]"
                        />
                        {loading ? (
                            <button
                                type="button"
                                onClick={handleStop}
                                className="btn-danger px-6 py-3 whitespace-nowrap"
                            >
                                <span aria-hidden="true">■</span> Stop
                            </button>
                        ) : (
                            <button
                                type="button"
                                onClick={() => run(goal)}
                                disabled={!goal.trim()}
                                className="btn-primary px-6 py-3 whitespace-nowrap"
                            >
                                Run Agent
                            </button>
                        )}
                    </div>

                    {images.length > 0 && (
                        <div className="flex flex-wrap gap-2">
                            {images.map((src, i) => (
                                <div key={i} className="relative inline-block">
                                    {/* eslint-disable-next-line @next/next/no-img-element */}
                                    <img
                                        src={src}
                                        alt={`Attachment ${i + 1}`}
                                        className="w-14 h-14 object-cover rounded-lg border border-[var(--border)]"
                                    />
                                    <button
                                        type="button"
                                        onClick={() =>
                                            setImages((prev) => prev.filter((_, idx) => idx !== i))
                                        }
                                        aria-label={`Remove attachment ${i + 1}`}
                                        className="absolute -top-1.5 -right-1.5 w-5 h-5 rounded-full bg-[var(--bg-primary)] border border-[var(--border)] text-[10px] flex items-center justify-center"
                                    >
                                        ✕
                                    </button>
                                </div>
                            ))}
                        </div>
                    )}

                    {!hasOutput && !loading && (
                        <div className="flex flex-wrap gap-2 pt-1">
                            {EXAMPLES.map((ex) => (
                                <button
                                    key={ex}
                                    type="button"
                                    onClick={() => setGoal(ex)}
                                    className="btn-ghost text-xs border border-[var(--border)] rounded-full px-3 py-1.5"
                                >
                                    {ex}
                                </button>
                            ))}
                        </div>
                    )}
                </div>

                {/* Human-in-the-Loop OS Approval Banner */}
                {pendingApproval && (
                    <div className="card-elevated p-4 border-[var(--warning)] bg-[var(--bg-card)] space-y-3 animate-fade-in">
                        <div className="flex items-center justify-between gap-2">
                            <span className="text-xs font-bold uppercase tracking-wider text-[var(--warning)]">
                                🛡️ Action Approval Required ({pendingApproval.id})
                            </span>
                            <span className="badge badge-accent">{pendingApproval.type}</span>
                        </div>
                        <p className="text-sm font-mono text-[var(--text-primary)] break-all bg-[var(--bg-primary)] rounded-lg px-3 py-2 border border-[var(--border)]">
                            {formatApprovalSummary(pendingApproval)}
                        </p>
                        <div className="flex gap-3">
                            <button
                                type="button"
                                disabled={approvalBusy}
                                onClick={() => handleDecision(true)}
                                className="btn-primary px-4 py-2 text-xs"
                            >
                                {approvalBusy ? "Submitting..." : "Approve"}
                            </button>
                            <button
                                type="button"
                                disabled={approvalBusy}
                                onClick={() => handleDecision(false)}
                                className="btn-danger px-4 py-2 text-xs"
                            >
                                Deny
                            </button>
                        </div>
                    </div>
                )}

                {error && (
                    <div className="flex items-start gap-3 rounded-lg border border-[var(--error)]/40 bg-[var(--error)]/10 px-3 py-2.5 animate-fade-in">
                        <span aria-hidden="true" className="text-sm">
                            ⚠️
                        </span>
                        <p className="flex-1 text-xs text-[var(--text-secondary)]">{error}</p>
                        <button
                            type="button"
                            onClick={() => run(goal)}
                            disabled={loading || !goal.trim()}
                            className="text-xs font-semibold text-[var(--accent)] hover:underline disabled:opacity-50"
                        >
                            Retry
                        </button>
                    </div>
                )}

                {/* Live Reasoning Trace */}
                {liveSteps.length > 0 && (
                    <div className="space-y-3 animate-fade-up">
                        <h3 className="text-xs font-semibold uppercase tracking-wider text-[var(--text-muted)]">
                            Reasoning Trace ({liveSteps.length}{" "}
                            {liveSteps.length === 1 ? "event" : "events"})
                        </h3>
                        <div className="space-y-2">
                            {liveSteps.map((step, i) => (
                                <div
                                    key={i}
                                    className="card p-4 flex gap-4 animate-fade-up"
                                    style={{ animationDelay: `${Math.min(i, 8) * 30}ms` }}
                                >
                                    <span className="text-[var(--accent)] font-mono font-bold text-xs shrink-0 uppercase">
                                        {step.step ? `S${step.step} · ` : ""}
                                        {step.kind.replace("_", " ")}
                                    </span>
                                    <p className="text-sm text-[var(--text-secondary)] leading-relaxed flex-1 whitespace-pre-wrap break-words font-mono">
                                        {step.text}
                                    </p>
                                </div>
                            ))}
                        </div>
                    </div>
                )}

                {loading && liveSteps.length === 0 && (
                    <div className="space-y-4 animate-fade-in" aria-label="Running agent">
                        <div className="skeleton h-4 w-1/4" />
                        <div className="space-y-3">
                            <div className="skeleton h-16 rounded-xl" />
                            <div className="skeleton h-16 rounded-xl" />
                        </div>
                    </div>
                )}

                {answer !== null && (
                    <div className="space-y-4 animate-fade-up">
                        <div className="space-y-3">
                            <h3 className="text-xs font-semibold uppercase tracking-wider text-[var(--text-muted)]">
                                Final Conclusion
                            </h3>
                            <div className="card-elevated p-5 sm:p-6 border-[var(--accent)]">
                                <MessageContent content={answer} />
                            </div>
                        </div>

                        <button
                            type="button"
                            onClick={() => {
                                setLiveSteps([]);
                                setAnswer(null);
                                setGoal("");
                            }}
                            className="btn-secondary text-sm px-4 py-2"
                        >
                            Run another task
                        </button>
                    </div>
                )}

                {!loading && !hasOutput && !error && (
                    <div className="flex flex-col items-center justify-center py-12 text-center">
                        <div
                            aria-hidden="true"
                            className="w-16 h-16 rounded-2xl bg-[var(--accent-muted)] flex items-center justify-center text-3xl mb-4"
                        >
                            🤖
                        </div>
                        <h3 className="text-lg font-medium text-[var(--text-primary)] mb-1">
                            Ready to run tasks
                        </h3>
                        <p className="text-[var(--text-muted)] text-sm max-w-md">
                            Enter a goal above and click Run Agent to stream reasoning steps live.
                        </p>
                    </div>
                )}
            </div>
        </div>
    );
}

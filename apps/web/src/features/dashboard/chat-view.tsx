"use client";

import { useQueryClient } from "@tanstack/react-query";
import { usePathname } from "next/navigation";
import { useEffect, useRef, useState, type FormEvent } from "react";
import { buttonClass } from "@/components/ui/card";
import { BouncingDots, WatchDogLoader } from "@/components/ui/loader";
import { StateIcon } from "./live-ops";
import { useToast } from "@/components/ui/toast";
import { Badge } from "@/components/ui/status-badge";
import type { AgentOutcome, PendingRequest, TraceStep } from "@/types/dashboard";
import { useAskAgent, useCommands, useIncidents, usePendingApprovals, useSite } from "./hooks";
import { useNow } from "@/lib/use-now";
import { RequestCard } from "./request-card";
import { TraceList } from "./trace-list";

type Message = {
  id: number;
  role: "user" | "agent";
  text: string;
  trace?: TraceStep[];
  requests?: PendingRequest[];
  outcome?: AgentOutcome;
  confidence?: "high" | "medium" | null;
};

/** A small label under an answer when the agent did not simply answer. "Not sure" is a normal, honest result. */
function AnswerLabel({ outcome, confidence }: { outcome?: AgentOutcome; confidence?: "high" | "medium" | null }) {
  if (outcome === "answered" && confidence) return <Badge tone={confidence === "high" ? "green" : "amber"}>Confidence: {confidence}</Badge>;
  switch (outcome) {
    case "unsure":
      return <Badge tone="gray">Not sure</Badge>;
    case "report_limit":
      return <Badge tone="amber">Cannot see the site</Badge>;
    case "refused":
      return <Badge tone="gray">Not something I do</Badge>;
    case "budget":
    case "step_limit":
      return <Badge tone="amber">Stopped early</Badge>;
    case "error":
      return <Badge tone="red">Could not check</Badge>;
    default:
      return null;
  }
}

const GENERAL_SUGGESTIONS = ["Is any of my sites down?", "Errors in the last hour", "How are CPU, memory and disk?"];
/** Typed commands that work the same way on WhatsApp. They are answered by the server without the assistant. */
const COMMAND_CHIPS = ["status", "pending", "help"];

/** What needs the owner right now: requests waiting for an answer and incidents that are open, as WhatsApp alerts would show them. */
function NeedsYou({ onAsk }: { onAsk: (question: string) => void }) {
  const commands = useCommands();
  const incidents = useIncidents();
  const now = useNow(15_000);
  const waiting = (commands.data ?? []).filter((c) => c.status === "pending_approval" && Date.parse(c.expiresAt) > now).slice(0, 3);
  const open = (incidents.data ?? []).filter((i) => i.status === "open").slice(0, 3);
  if (waiting.length === 0 && open.length === 0) return null;
  return (
    <section aria-label="Needs you" className="space-y-2 rounded-xl border border-foreground/20 bg-foreground/5 p-3">
      <h3 className="text-xs font-semibold uppercase tracking-wide opacity-70">Needs you</h3>
      {waiting.map((c) => (
        <RequestCard
          key={c.id}
          compact
          request={{ id: c.id, site: c.siteName, action: c.action, target: c.target, minutesLeft: Math.max(0, Math.round((Date.parse(c.expiresAt) - now) / 60_000)) }}
        />
      ))}
      {open.map((i) => (
        <div key={i.id} className="rounded-xl border border-foreground/20 p-2.5 text-sm">
          <p className="font-medium">{i.summary}</p>
          <p className="text-xs opacity-60">{i.siteName}</p>
          <button
            type="button"
            onClick={() => onAsk(`Why is ${i.siteName} having this problem: ${i.summary}`.slice(0, MAX_QUESTION_LENGTH))}
            className="mt-2 text-xs underline"
          >
            Ask why
          </button>
        </div>
      ))}
    </section>
  );
}

/** The site id when the user is on a site page, so questions can be about that site. */
function siteIdFromPath(pathname: string): string | null {
  const match = /^\/sites\/([^/]+)$/.exec(pathname);
  return match && match[1] !== "new" ? match[1] : null;
}
const MAX_QUESTION_LENGTH = 500;
const HISTORY_TURNS = 6;

/**
 * The chat, as a small widget fixed at the bottom left of every screen. The panel stays mounted
 * while closed, so the conversation is kept when you close it or move between pages.
 */
export function ChatWidget() {
  const toast = useToast();
  const ask = useAskAgent();
  const queryClient = useQueryClient();
  const pending = usePendingApprovals();
  const siteId = siteIdFromPath(usePathname());
  const site = useSite(siteId ?? "", Boolean(siteId));
  const siteName = siteId ? site.data?.name : undefined;
  const suggestions = siteName ? [`Why is ${siteName} down?`, "Errors in the last hour", `How is ${siteName} doing on CPU and memory?`] : GENERAL_SUGGESTIONS;
  const [open, setOpen] = useState(false);
  const [messages, setMessages] = useState<Message[]>([]);
  const [text, setText] = useState("");
  const [showSteps, setShowSteps] = useState<number | null>(null);
  // The steps of the question being answered now, as they arrive.
  const [liveSteps, setLiveSteps] = useState<TraceStep[]>([]);
  const nextId = useRef(0);
  const bottom = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (open) bottom.current?.scrollIntoView({ block: "end" });
  }, [open, messages, showSteps, ask.isPending, liveSteps]);

  useEffect(() => {
    if (!open) return;
    const onKey = (event: KeyboardEvent) => event.key === "Escape" && setOpen(false);
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open]);

  function send(question: string) {
    const clean = question.trim();
    if (!clean || ask.isPending) return;
    // The last turns, taken before this question is added, so the assistant can understand a follow-up such as "and the memory?".
    const history = messages.slice(-HISTORY_TURNS).map((m) => ({ role: m.role === "user" ? ("owner" as const) : ("assistant" as const), text: m.text.slice(0, 1000) }));
    setMessages((current) => [...current, { id: nextId.current++, role: "user", text: clean }]);
    setText("");
    setLiveSteps([]);
    ask.mutate({ question: clean, siteId: siteName ? (siteId ?? undefined) : undefined, history, onStep: (step) => setLiveSteps((current) => [...current, step]) }, {
      onSuccess: (reply) => {
        setLiveSteps([]);
        setMessages((current) => [
          ...current,
          { id: nextId.current++, role: "agent", text: reply.answer, trace: reply.trace, requests: reply.requests, outcome: reply.outcome, confidence: reply.confidence },
        ]);
        // An approval typed in the chat changes what the Approvals page shows: every screen is refreshed.
        if (reply.outcome === "command") queryClient.invalidateQueries({ queryKey: ["dash"] });
      },
      onError: (error) => {
        setLiveSteps([]);
        toast.error(error.message);
      },
    });
  }

  function onSubmit(event: FormEvent) {
    event.preventDefault();
    send(text);
  }

  return (
    <div className="fixed right-4 bottom-4 z-40 flex flex-col items-end gap-3 2xl:right-[364px]">
      <section
        id="chat-panel"
        aria-label="Chat"
        hidden={!open}
        className="panel pop-in flex h-[min(36rem,calc(100vh-6rem))] w-[calc(100vw-2rem)] max-w-sm flex-col overflow-hidden rounded-3xl bg-white shadow-2xl"
      >
        <header className="flex items-center justify-between gap-3 bg-gradient-to-r from-indigo-600 to-teal-600 px-4 py-3 text-white">
          <WatchDogLoader size={38} calm />
          <div className="min-w-0 flex-1">
            <h2 className="text-sm font-semibold">Ask WatchDog</h2>
            <p className="text-xs text-indigo-100">
              {siteName ? `About ${siteName}. ` : ""}It reads your servers, and asks you before it changes anything.
            </p>
          </div>
          <button type="button" onClick={() => setOpen(false)} aria-label="Close chat" className="rounded-lg p-1 text-lg leading-none text-white/80 hover:bg-white/15 hover:text-white">
            &times;
          </button>
        </header>

        <div className="flex-1 space-y-3 overflow-y-auto p-4" aria-live="polite">
          <NeedsYou onAsk={send} />
          {messages.length === 0 && (
            <div className="space-y-3 text-sm">
              <p className="opacity-70">Try one of these:</p>
              <div className="flex flex-wrap gap-2">
                {[...suggestions, ...COMMAND_CHIPS].map((s) => (
                  <button
                    key={s}
                    type="button"
                    onClick={() => send(s)}
                    className="rounded-full border border-indigo-200 bg-indigo-50 px-3 py-1 text-xs font-medium text-indigo-700 transition hover:-translate-y-0.5 hover:bg-indigo-100"
                  >
                    {s}
                  </button>
                ))}
              </div>
            </div>
          )}

          {messages.map((m) =>
            m.role === "user" ? (
              <div key={m.id} className="pop-in ml-auto w-fit max-w-[85%] rounded-2xl rounded-br-md bg-gradient-to-br from-indigo-600 to-indigo-500 px-4 py-2 text-sm text-white shadow-[0_8px_18px_-8px_rgba(79,70,229,0.7)]">
                {m.text}
              </div>
            ) : (
              <div key={m.id} className="rise max-w-[92%] rounded-2xl rounded-bl-md border border-edge bg-slate-50 px-4 py-2 text-sm">
                <p className="whitespace-pre-line">{m.text}</p>
                {m.requests && m.requests.length > 0 && (
                  <div className="mt-2 space-y-2">
                    {m.requests.map((r) => (
                      <RequestCard key={r.id} compact request={{ id: r.id, site: r.siteName, action: r.action, target: r.target, minutesLeft: r.minutesLeft, code: r.code }} />
                    ))}
                  </div>
                )}
                <div className="mt-2 empty:hidden">
                  <AnswerLabel outcome={m.outcome} confidence={m.confidence} />
                </div>
                {m.trace && m.trace.some((t) => t.kind === "tool") && (
                  <p className="mt-2 text-xs opacity-70">
                    <span className="font-medium">Tools used:</span>{" "}
                    {m.trace.filter((t) => t.kind === "tool").map((t) => t.title).join(", ")}
                  </p>
                )}
                {m.trace && (
                  <>
                    <button
                      type="button"
                      aria-expanded={showSteps === m.id}
                      onClick={() => setShowSteps(showSteps === m.id ? null : m.id)}
                      className="mt-2 text-xs underline opacity-70 hover:opacity-100"
                    >
                      {showSteps === m.id ? "Hide steps" : "How was this answered?"}
                    </button>
                    {showSteps === m.id && (
                      <div className="mt-3">
                        <TraceList steps={m.trace} />
                      </div>
                    )}
                  </>
                )}
              </div>
            ),
          )}

          {ask.isPending && (
            <div className="rise rounded-2xl rounded-bl-md border border-indigo-200 bg-indigo-50/60 p-3 text-sm" role="status">
              <div className="flex items-center gap-2.5">
                <WatchDogLoader size={34} />
                <p className="font-semibold text-indigo-800">
                  {liveSteps.length ? "Working on it" : "Thinking"}
                  <BouncingDots />
                </p>
              </div>
              <div className="mt-2 h-1 overflow-hidden rounded-full bg-indigo-100">
                <div className="indeterminate h-full w-2/5 rounded-full bg-gradient-to-r from-indigo-500 to-teal-400" />
              </div>
              {liveSteps.length > 0 && (
                <ol className="mt-2.5 space-y-1.5 border-l-2 border-indigo-200 pl-3 text-xs">
                  {liveSteps.map((step, i) => (
                    <li key={step.id} className="slide-in flex items-start gap-2">
                      <StateIcon state={i === liveSteps.length - 1 ? "running" : "done"} size={15} />
                      <span className="min-w-0">
                        <span className="font-semibold">{step.title}</span>
                        {step.detail && <span className="block truncate text-dim">{step.detail}</span>}
                      </span>
                    </li>
                  ))}
                </ol>
              )}
            </div>
          )}
          <div ref={bottom} />
        </div>

        <form onSubmit={onSubmit} className="flex gap-2 border-t border-edge bg-white p-3">
          <label htmlFor="question" className="sr-only">
            Your question
          </label>
          <input
            id="question"
            value={text}
            onChange={(e) => setText(e.target.value)}
            maxLength={MAX_QUESTION_LENGTH}
            placeholder="Ask, or type status, pending, approve CODE..."
            autoComplete="off"
            className="min-w-0 flex-1 rounded-xl border border-edge bg-slate-50 px-3 py-2 text-sm outline-none transition focus:border-indigo-400 focus:bg-white focus:ring-4 focus:ring-indigo-100"
          />
          <button type="submit" disabled={ask.isPending || !text.trim()} className={buttonClass}>
            Send
          </button>
        </form>
      </section>

      <button
        type="button"
        aria-expanded={open}
        aria-controls="chat-panel"
        onClick={() => setOpen((value) => !value)}
        className="group inline-flex items-center gap-2 rounded-full bg-gradient-to-r from-indigo-600 to-teal-600 py-1.5 pr-5 pl-1.5 text-sm font-bold text-white shadow-[0_14px_30px_-10px_rgba(79,70,229,0.8)] transition duration-300 hover:-translate-y-1 hover:shadow-[0_20px_36px_-10px_rgba(79,70,229,0.85)]"
      >
        <span className="rounded-full bg-white p-0.5 transition-transform duration-500 group-hover:rotate-12"><WatchDogLoader size={34} calm /></span>
        {open ? "Close chat" : "Ask WatchDog"}
        {!open && pending > 0 && (
          <span className="pop-in rounded-full bg-pink-500 px-1.5 text-xs font-bold text-white" aria-label={`${pending} waiting for you`}>
            {pending}
          </span>
        )}
      </button>
    </div>
  );
}

"use client";

import { usePathname } from "next/navigation";
import { useEffect, useRef, useState, type FormEvent } from "react";
import { buttonClass } from "@/components/ui/card";
import { useToast } from "@/components/ui/toast";
import { Badge } from "@/components/ui/status-badge";
import type { AgentOutcome, TraceStep } from "@/types/dashboard";
import { useAskAgent, useSite } from "./hooks";
import { TraceList } from "./trace-list";

type Message = {
  id: number;
  role: "user" | "agent";
  text: string;
  trace?: TraceStep[];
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

/** The site id when the user is on a site page, so questions can be about that site. */
function siteIdFromPath(pathname: string): string | null {
  const match = /^\/sites\/([^/]+)$/.exec(pathname);
  return match && match[1] !== "new" ? match[1] : null;
}
const MAX_QUESTION_LENGTH = 500;

/**
 * The chat, as a small widget fixed at the bottom left of every screen. The panel stays mounted
 * while closed, so the conversation is kept when you close it or move between pages.
 */
export function ChatWidget() {
  const toast = useToast();
  const ask = useAskAgent();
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
    setMessages((current) => [...current, { id: nextId.current++, role: "user", text: clean }]);
    setText("");
    setLiveSteps([]);
    ask.mutate({ question: clean, siteId: siteName ? (siteId ?? undefined) : undefined, onStep: (step) => setLiveSteps((current) => [...current, step]) }, {
      onSuccess: (reply) => {
        setLiveSteps([]);
        setMessages((current) => [
          ...current,
          { id: nextId.current++, role: "agent", text: reply.answer, trace: reply.trace, outcome: reply.outcome, confidence: reply.confidence },
        ]);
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
    <div className="fixed bottom-4 left-4 z-40 flex flex-col items-start gap-3">
      <section
        id="chat-panel"
        aria-label="Chat"
        hidden={!open}
        className="flex h-[min(34rem,calc(100vh-6rem))] w-[calc(100vw-2rem)] max-w-sm flex-col rounded-2xl border border-foreground/20 bg-background shadow-2xl"
      >
        <header className="flex items-center justify-between border-b border-foreground/15 px-4 py-3">
          <div>
            <h2 className="text-sm font-semibold">Ask WatchDog</h2>
            <p className="text-xs opacity-60">
              {siteName ? `About ${siteName}. ` : ""}It can read your sites. It cannot change anything.
            </p>
          </div>
          <button type="button" onClick={() => setOpen(false)} aria-label="Close chat" className="rounded p-1 text-lg leading-none opacity-70 hover:opacity-100">
            &times;
          </button>
        </header>

        <div className="flex-1 space-y-3 overflow-y-auto p-4" aria-live="polite">
          {messages.length === 0 && (
            <div className="space-y-3 text-sm">
              <p className="opacity-70">Try one of these:</p>
              <div className="flex flex-wrap gap-2">
                {suggestions.map((s) => (
                  <button
                    key={s}
                    type="button"
                    onClick={() => send(s)}
                    className="rounded-full border border-foreground/25 px-3 py-1 text-xs hover:bg-foreground/10"
                  >
                    {s}
                  </button>
                ))}
              </div>
            </div>
          )}

          {messages.map((m) =>
            m.role === "user" ? (
              <div key={m.id} className="ml-auto w-fit max-w-[85%] rounded-2xl bg-foreground px-4 py-2 text-sm text-background">
                {m.text}
              </div>
            ) : (
              <div key={m.id} className="max-w-[92%] rounded-2xl border border-foreground/20 px-4 py-2 text-sm">
                <p>{m.text}</p>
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
            <div className="text-sm opacity-70" role="status">
              <p>Looking into it...</p>
              {liveSteps.length > 0 && (
                <ul className="mt-1 space-y-0.5 text-xs">
                  {liveSteps.map((step) => (
                    <li key={step.id}>
                      <span aria-hidden>&#10003; </span>
                      {step.title}
                    </li>
                  ))}
                </ul>
              )}
            </div>
          )}
          <div ref={bottom} />
        </div>

        <form onSubmit={onSubmit} className="flex gap-2 border-t border-foreground/15 p-3">
          <label htmlFor="question" className="sr-only">
            Your question
          </label>
          <input
            id="question"
            value={text}
            onChange={(e) => setText(e.target.value)}
            maxLength={MAX_QUESTION_LENGTH}
            placeholder="Ask about your sites..."
            autoComplete="off"
            className="min-w-0 flex-1 rounded-lg border border-foreground/25 bg-transparent px-3 py-2 text-sm outline-none focus:border-foreground"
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
        className="rounded-full bg-foreground px-5 py-3 text-sm font-medium text-background shadow-lg hover:opacity-90"
      >
        {open ? "Close chat" : "Ask WatchDog"}
      </button>
    </div>
  );
}

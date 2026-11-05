"use client";

import { useEffect, useRef, useState, type FormEvent } from "react";
import { Card, PageHeader, buttonClass } from "@/components/ui/card";
import { useToast } from "@/components/ui/toast";
import type { TraceStep } from "@/types/dashboard";
import { useAskAgent } from "./hooks";
import { TraceList } from "./trace-list";

type Message = { id: number; role: "user" | "agent"; text: string; trace?: TraceStep[] };

const SUGGESTIONS = ["Is any of my sites down?", "Why is my shop slow?", "How are CPU, memory and disk?"];
const MAX_QUESTION_LENGTH = 500;

export function ChatView() {
  const toast = useToast();
  const ask = useAskAgent();
  const [messages, setMessages] = useState<Message[]>([]);
  const [text, setText] = useState("");
  const [selected, setSelected] = useState<number | null>(null);
  const nextId = useRef(0);
  const bottom = useRef<HTMLDivElement>(null);

  useEffect(() => {
    bottom.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [messages, ask.isPending]);

  function send(question: string) {
    const clean = question.trim();
    if (!clean || ask.isPending) return;
    setMessages((current) => [...current, { id: nextId.current++, role: "user", text: clean }]);
    setText("");
    ask.mutate(clean, {
      onSuccess: (reply) => {
        const id = nextId.current++;
        setMessages((current) => [...current, { id, role: "agent", text: reply.answer, trace: reply.trace }]);
        setSelected(id);
      },
      onError: (error) => toast.error(error.message),
    });
  }

  function onSubmit(event: FormEvent) {
    event.preventDefault();
    send(text);
  }

  const trace = messages.find((m) => m.id === selected)?.trace;

  return (
    <>
      <PageHeader title="Chat" subtitle="Ask about your sites. The panel on the right shows how each answer was found." />

      <div className="grid gap-4 lg:grid-cols-[1fr_20rem]">
        <Card className="flex h-[32rem] flex-col p-0">
          <div className="flex-1 space-y-3 overflow-y-auto p-4" aria-live="polite">
            {messages.length === 0 && (
              <div className="space-y-3 text-sm">
                <p className="opacity-70">Try one of these:</p>
                <div className="flex flex-wrap gap-2">
                  {SUGGESTIONS.map((s) => (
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
                <div key={m.id} className="ml-auto max-w-[85%] rounded-2xl bg-foreground px-4 py-2 text-sm text-background">
                  {m.text}
                </div>
              ) : (
                <button
                  key={m.id}
                  type="button"
                  onClick={() => setSelected(m.id)}
                  aria-pressed={selected === m.id}
                  className={`block max-w-[85%] rounded-2xl border px-4 py-2 text-left text-sm ${
                    selected === m.id ? "border-foreground" : "border-foreground/20 hover:bg-foreground/5"
                  }`}
                >
                  {m.text}
                </button>
              ),
            )}

            {ask.isPending && <p className="text-sm opacity-60">Looking into it...</p>}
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
        </Card>

        <Card className="h-fit lg:max-h-[32rem] lg:overflow-y-auto">
          <h2 className="mb-3 font-semibold">How it was answered</h2>
          {trace ? <TraceList steps={trace} /> : <p className="text-sm opacity-70">Ask something to see the steps here.</p>}
        </Card>
      </div>
    </>
  );
}

"use client";

import { useId, useState } from "react";
import { CircleCheck, CircleX, Database, TriangleAlert } from "lucide-react";
import { Card } from "@/components/ui/card";
import { useToast } from "@/components/ui/toast";
import type { ClearLevel, ClearResult } from "@/types/dashboard";
import { useClearData } from "./hooks";

const WORD: Record<ClearLevel, string> = { data: "CLEAR", everything: "DELETE EVERYTHING" };

const LEVELS: { id: ClearLevel; title: string; text: string; goes: string[]; stays: string[] }[] = [
  {
    id: "data",
    title: "Clear the data",
    text: "Frees the space. The collector keeps working and new data starts at once.",
    goes: ["Samples and charts", "Logs and incidents", "Agent runs and their steps", "Actions and the audit log", "WhatsApp chat history"],
    stays: ["Your login and account", "Your sites, domains and collector tokens", "WhatsApp numbers", "Every setting"],
  },
  {
    id: "everything",
    title: "Delete everything",
    text: "Only your login stays. Each site has to be added, verified and installed again.",
    goes: ["Everything in “Clear the data”", "Your sites, verified domains and collector tokens"],
    stays: ["Your login and account", "WhatsApp numbers", "Alert and AI settings"],
  },
];

/** "Clean the database": frees space on the database plan. Two levels; the login always stays. Typed confirmation (HCI: an action that cannot be undone needs a deliberate step, and says what it does before it does it). */
export function CleanDatabaseCard() {
  const toast = useToast();
  const clear = useClearData();
  const [level, setLevel] = useState<ClearLevel>("data");
  const [typed, setTyped] = useState("");
  const [result, setResult] = useState<ClearResult | null>(null);
  const inputId = useId();
  const chosen = LEVELS.find((l) => l.id === level)!;
  const ready = typed.trim().toUpperCase() === WORD[level];

  function run() {
    clear.mutate(
      { level, confirm: typed },
      {
        onSuccess: (done) => {
          setResult(done);
          setTyped("");
          if (done.failed.length) toast.error(`Some tables could not be cleared: ${done.failed.join(", ")}. Try again.`);
          else toast.success(`${done.total.toLocaleString()} rows deleted. Your login was kept.`);
        },
        onError: (error) => toast.error(error.message),
      },
    );
  }

  return (
    <Card>
      <div className="flex items-start gap-3">
        <span className="grid size-10 shrink-0 place-items-center rounded-xl bg-red-50 text-red-700 ring-1 ring-red-200" aria-hidden>
          <Database className="size-5" />
        </span>
        <div className="min-w-0">
          <h2 className="font-semibold">Clean the database</h2>
          <p className="text-sm text-dim">
            When the database plan is nearly full. Your login always stays. This cannot be undone. To stop new data from piling up, pause the
            collector of a site above.
          </p>
        </div>
      </div>

      <fieldset className="mt-4 grid gap-3 sm:grid-cols-2">
        <legend className="sr-only">How much to delete</legend>
        {LEVELS.map((option) => {
          const on = option.id === level;
          return (
            <label
              key={option.id}
              className={`cursor-pointer rounded-xl border-2 p-3 text-sm transition ${on ? (option.id === "everything" ? "border-red-500 bg-red-50/60" : "border-indigo-500 bg-indigo-50/60") : "border-edge bg-white/70 hover:border-slate-400"}`}
            >
              <span className="flex items-center gap-2 font-semibold">
                <input
                  type="radio"
                  name="clear-level"
                  value={option.id}
                  checked={on}
                  onChange={() => {
                    setLevel(option.id);
                    setTyped("");
                  }}
                  className="size-4 accent-indigo-600"
                />
                {option.title}
              </span>
              <span className="mt-1 block text-xs text-dim">{option.text}</span>
            </label>
          );
        })}
      </fieldset>

      <div className="mt-3 grid gap-3 text-sm sm:grid-cols-2">
        <div className="rounded-xl border border-red-200 bg-red-50/50 p-3">
          <p className="mb-1 flex items-center gap-1.5 font-semibold text-red-700">
            <CircleX className="size-4" aria-hidden /> Deleted
          </p>
          <ul className="list-disc space-y-0.5 pl-5 text-slate-700">
            {chosen.goes.map((item) => (
              <li key={item}>{item}</li>
            ))}
          </ul>
        </div>
        <div className="rounded-xl border border-emerald-200 bg-emerald-50/50 p-3">
          <p className="mb-1 flex items-center gap-1.5 font-semibold text-emerald-800">
            <CircleCheck className="size-4" aria-hidden /> Kept
          </p>
          <ul className="list-disc space-y-0.5 pl-5 text-slate-700">
            {chosen.stays.map((item) => (
              <li key={item}>{item}</li>
            ))}
          </ul>
        </div>
      </div>

      <div className="mt-4 flex flex-col gap-2 sm:flex-row sm:items-end">
        <div className="min-w-0 flex-1">
          <label htmlFor={inputId} className="mb-1 block text-sm">
            Type <strong className="font-mono">{WORD[level]}</strong> to confirm
          </label>
          <input
            id={inputId}
            value={typed}
            onChange={(e) => setTyped(e.target.value)}
            autoComplete="off"
            spellCheck={false}
            maxLength={40}
            className="w-full rounded-lg border border-slate-400 bg-white px-3 py-2 font-mono text-sm shadow-sm outline-none transition focus:border-red-500 focus:ring-4 focus:ring-red-100"
          />
        </div>
        <button
          type="button"
          disabled={!ready || clear.isPending}
          onClick={run}
          className="inline-flex items-center justify-center gap-2 rounded-xl bg-gradient-to-b from-red-500 to-red-600 px-4 py-2 text-sm font-semibold text-white shadow-[0_6px_16px_-4px_rgba(220,38,38,0.55)] transition hover:-translate-y-0.5 active:translate-y-0 disabled:translate-y-0 disabled:opacity-40 disabled:shadow-none"
        >
          <TriangleAlert className="size-4" aria-hidden />
          {clear.isPending ? "Deleting..." : chosen.title}
        </button>
      </div>

      {result && (
        <div role="status" className="mt-4 rounded-xl border border-edge bg-white/70 p-3 text-sm">
          <p className="font-semibold">
            {result.total.toLocaleString()} rows deleted{result.failed.length ? `, ${result.failed.length} table(s) not cleared` : ""}.
          </p>
          <p className="mt-1 text-xs text-dim">
            {Object.entries(result.deleted)
              .filter(([, n]) => n > 0)
              .map(([table, n]) => `${table.replaceAll("_", " ")} ${n.toLocaleString()}`)
              .join(" · ") || "There was nothing to delete."}
          </p>
          <p className="mt-1 text-xs text-dim">The database may take a few minutes to show the freed space.</p>
        </div>
      )}
    </Card>
  );
}

"use client";

import Link from "next/link";
import { useMemo, useState } from "react";
import { Bar, BarChart, CartesianGrid, Cell, Legend, Pie, PieChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { ArrowDownToLine, ArrowUpFromLine, Bot, Coins, Cpu, Layers, MessageCircle, MonitorSmartphone, Settings2, Siren, Sparkles } from "lucide-react";
import { PageHeader, StatCard } from "@/components/ui/card";
import { Empty, LoadError, Loading } from "@/components/ui/query-state";
import { PROVIDER_LABEL, compactNumber, formatUsd, priceOf, summarizeUsage, type UsageGroup, type UsageSummary, type UsageTotals } from "@/lib/ai-usage";
import type { AiProviderId } from "@/types/dashboard";
import { useAiUsage } from "./hooks";

const PERIODS = [
  { days: 1, label: "Today" },
  { days: 7, label: "7 days" },
  { days: 30, label: "30 days" },
  { days: 90, label: "90 days" },
] as const;

/** Each provider keeps one colour everywhere on the page (and its name is always written next to it). */
const PROVIDER_STYLE: Record<AiProviderId | "unknown", { colour: string; pill: string; ring: string }> = {
  openai: { colour: "#0d9488", pill: "bg-teal-50 text-teal-800 ring-teal-200", ring: "from-teal-500 to-emerald-500" },
  anthropic: { colour: "#d97706", pill: "bg-amber-50 text-amber-800 ring-amber-200", ring: "from-amber-500 to-orange-500" },
  unknown: { colour: "#94a3b8", pill: "bg-slate-100 text-slate-700 ring-slate-200", ring: "from-slate-400 to-slate-500" },
};
const CHANNEL_ICON = { web: MonitorSmartphone, whatsapp: MessageCircle, incident: Siren } as const;

const axisTick = { fontSize: 12, fill: "#526077" };
const tooltipStyle = { background: "rgba(255,255,255,0.97)", border: "1px solid rgba(79,70,229,0.25)", borderRadius: 12, fontSize: 13, color: "#0f172a" };
const full = (n: number) => n.toLocaleString();

/**
 * How much the assistant used the language model: tokens in (the question, the tool results and the instructions) and out (what the
 * model wrote), the estimated cost, and which provider and model did the work (OpenAI or Claude), per day, per model and per channel.
 */
export function AiUsageView() {
  const [days, setDays] = useState<number>(30);
  const usage = useAiUsage(days);
  // The page is asked again every 15 s; the summary is worked out from the rows it got (the clock is read with the rows).
  const summary = useMemo(() => (usage.data ? summarizeUsage(usage.data.rows, usage.data.days, usage.dataUpdatedAt) : null), [usage.data, usage.dataUpdatedAt]);
  const current = usage.data?.current ?? null;
  const t = summary?.totals;
  const priced = (t?.costUsd ?? 0) > 0;

  return (
    <>
      <PageHeader
        title="AI usage"
        subtitle="Tokens and cost of every answer, and which AI provider and model gave it."
        action={
          <div role="radiogroup" aria-label="Period" className="inline-flex rounded-2xl bg-white p-1 shadow-sm ring-1 ring-edge">
            {PERIODS.map((p) => (
              <button
                key={p.days}
                type="button"
                role="radio"
                aria-checked={days === p.days}
                onClick={() => setDays(p.days)}
                className={`min-h-9 rounded-xl px-3 text-[13px] font-semibold transition sm:px-4 ${
                  days === p.days ? "bg-gradient-to-r from-indigo-600 to-indigo-500 text-white shadow-md" : "text-slate-600 hover:bg-indigo-50 hover:text-indigo-700"
                }`}
              >
                {p.label}
              </button>
            ))}
          </div>
        }
      />

      <CurrentModel current={current} loading={usage.isPending} />

      {usage.isPending && <Loading label="Adding up the tokens..." />}
      {usage.isError && !usage.data && <LoadError message="Could not load the usage." onRetry={() => usage.refetch()} />}

      {summary && t && (
        <>
          <div className="mb-6 grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-6">
            <StatCard icon={Layers} label="Total tokens" value={compactNumber(t.tokens)} hint={`${full(t.tokens)} tokens`} />
            <StatCard icon={ArrowDownToLine} label="Input" value={compactNumber(t.promptTokens)} hint="sent to the model" />
            <StatCard icon={ArrowUpFromLine} label="Output" value={compactNumber(t.completionTokens)} hint="written by the model" />
            <StatCard icon={Coins} label="Cost (est.)" value={priced ? formatUsd(t.costUsd) : "-"} hint={priced ? `in ${formatUsd(t.inputCostUsd)} + out ${formatUsd(t.outputCostUsd)}` : "no price for these models"} />
            <StatCard icon={Bot} label="Answers" value={full(t.runs)} hint={t.failed ? `${t.failed} failed` : "none failed"} />
            <StatCard icon={Cpu} label="Per answer" value={t.runs ? compactNumber(Math.round(t.tokens / t.runs)) : "-"} hint="tokens on average" />
          </div>

          {t.runs === 0 ? (
            <Empty>No answers in this period. Ask WatchDog something in the chat or on WhatsApp and the tokens show up here.</Empty>
          ) : (
            <>
              <div className="mb-6 grid gap-4 xl:grid-cols-3">
                <section className="panel card3d rise min-w-0 p-5 xl:col-span-2">
                  <h2 className="text-base font-bold">Tokens per day</h2>
                  <p className="text-[13px] text-dim">Input and output, stacked. Hover a bar for the numbers.</p>
                  <div className="mt-4 h-72">
                    <ResponsiveContainer width="100%" height="100%">
                      <BarChart data={summary.byDay} margin={{ top: 4, right: 8, left: 0, bottom: 0 }}>
                        <CartesianGrid stroke="rgba(15,23,42,0.07)" vertical={false} />
                        <XAxis dataKey="label" tick={axisTick} tickLine={false} axisLine={false} minTickGap={16} />
                        <YAxis tick={axisTick} tickLine={false} axisLine={false} width={52} tickFormatter={(v: number) => compactNumber(v)} />
                        <Tooltip contentStyle={tooltipStyle} cursor={{ fill: "rgba(99,102,241,0.06)" }} formatter={(v) => full(Number(v))} />
                        <Legend iconType="circle" wrapperStyle={{ fontSize: 13 }} />
                        <Bar dataKey="promptTokens" name="Input" stackId="t" fill="#4f46e5" />
                        <Bar dataKey="completionTokens" name="Output" stackId="t" fill="#0d9488" radius={[6, 6, 0, 0]} />
                      </BarChart>
                    </ResponsiveContainer>
                  </div>
                </section>

                <section className="panel card3d rise min-w-0 p-5">
                  <h2 className="text-base font-bold">By provider</h2>
                  <p className="text-[13px] text-dim">Share of all tokens.</p>
                  <div className="relative mx-auto mt-2 h-48 max-w-[240px]">
                    <ResponsiveContainer width="100%" height="100%">
                      <PieChart>
                        <Pie data={summary.byProvider} dataKey="tokens" nameKey="label" innerRadius="62%" outerRadius="92%" paddingAngle={3} stroke="none">
                          {summary.byProvider.map((p) => (
                            <Cell key={p.key} fill={PROVIDER_STYLE[p.key as AiProviderId | "unknown"].colour} />
                          ))}
                        </Pie>
                        <Tooltip contentStyle={tooltipStyle} formatter={(v) => `${full(Number(v))} tokens`} />
                      </PieChart>
                    </ResponsiveContainer>
                    <div className="pointer-events-none absolute inset-0 grid place-items-center text-center">
                      <div>
                        <p className="text-2xl font-extrabold tabular-nums">{compactNumber(t.tokens)}</p>
                        <p className="text-xs text-dim">tokens</p>
                      </div>
                    </div>
                  </div>
                  <ul className="mt-3 space-y-2.5">
                    {summary.byProvider.map((p) => (
                      <ShareRow key={p.key} group={p} total={t.tokens} colour={PROVIDER_STYLE[p.key as AiProviderId | "unknown"].colour} />
                    ))}
                  </ul>
                </section>
              </div>

              <div className="grid gap-4 xl:grid-cols-3">
                <CostTable summary={summary} />

                <section className="panel card3d rise min-w-0 p-5">
                  <h2 className="text-base font-bold">By channel</h2>
                  <p className="text-[13px] text-dim">Where the questions came from.</p>
                  <ul className="mt-4 space-y-4">
                    {summary.byChannel.map((c) => {
                      const Icon = CHANNEL_ICON[c.key as keyof typeof CHANNEL_ICON] ?? Bot;
                      const share = t.tokens ? (c.tokens / t.tokens) * 100 : 0;
                      return (
                        <li key={c.key} className="flex items-center gap-3">
                          <span className="grid size-10 shrink-0 place-items-center rounded-xl bg-indigo-50 text-indigo-700 ring-1 ring-indigo-100">
                            <Icon aria-hidden className="size-5" />
                          </span>
                          <div className="min-w-0 flex-1">
                            <div className="flex items-baseline justify-between gap-2 text-sm">
                              <span className="truncate font-semibold">{c.label}</span>
                              <span className="shrink-0 text-xs text-dim tabular-nums">
                                {full(c.runs)} answers · {compactNumber(c.tokens)}
                              </span>
                            </div>
                            <div className="mt-1.5 h-2 overflow-hidden rounded-full bg-slate-100">
                              <div className="h-full rounded-full bg-gradient-to-r from-indigo-500 to-teal-500 transition-[width] duration-700" style={{ width: `${share}%` }} />
                            </div>
                          </div>
                        </li>
                      );
                    })}
                  </ul>
                </section>
              </div>
            </>
          )}
        </>
      )}
    </>
  );
}

/**
 * The cost, worked out from the tokens with each model's list price: one block per provider (OpenAI, Claude) with a row per model (its
 * price per million tokens, the tokens in and out, what each cost and the total), the provider's subtotal under it, and the grand total.
 */
function CostTable({ summary }: { summary: UsageSummary }) {
  const t = summary.totals;
  const providers = summary.byProvider.map((p) => ({ provider: p, models: summary.byModel.filter((m) => m.provider === p.key) }));
  const money = (v: number, has: boolean) => (has ? formatUsd(v) : "-");
  return (
    <section className="panel card3d rise min-w-0 p-5 xl:col-span-2">
      <h2 className="text-base font-bold">Cost by provider and model</h2>
      <p className="text-[13px] text-dim">Tokens times each model&apos;s list price per million tokens, input and output priced separately.</p>
      <div className="scroll-soft mt-3 overflow-x-auto">
        <table className="w-full min-w-[720px] text-left text-sm">
          <thead>
            <tr className="border-b border-edge text-[11px] tracking-wide text-slate-600 uppercase">
              <th className="py-2 pr-3 font-semibold">Model</th>
              <th className="py-2 pr-3 text-right font-semibold">Price / 1M<br />in · out</th>
              <th className="py-2 pr-3 text-right font-semibold">Answers</th>
              <th className="py-2 pr-3 text-right font-semibold">Input tokens</th>
              <th className="py-2 pr-3 text-right font-semibold">Output tokens</th>
              <th className="py-2 pr-3 text-right font-semibold">Input cost</th>
              <th className="py-2 pr-3 text-right font-semibold">Output cost</th>
              <th className="py-2 text-right font-semibold">Total</th>
            </tr>
          </thead>
          {providers.map(({ provider, models }) => {
            const style = PROVIDER_STYLE[provider.key as AiProviderId | "unknown"];
            return (
              <tbody key={provider.key} className="border-b-2 border-edge">
                <tr>
                  <td colSpan={8} className="pt-4 pb-1">
                    <span className={`inline-flex items-center gap-2 rounded-full px-2.5 py-0.5 text-xs font-bold ring-1 ${style.pill}`}>
                      <span aria-hidden className="size-2 rounded-full" style={{ background: style.colour }} />
                      {provider.label}
                    </span>
                  </td>
                </tr>
                {models.map((m) => {
                  const price = priceOf(m.key);
                  const split = m.inputCostUsd + m.outputCostUsd > 0;
                  return (
                    <tr key={m.key} className="border-t border-edge/60 hover:bg-indigo-50/40">
                      <td className="py-2.5 pr-3 font-mono text-[13px] font-semibold">{m.label}</td>
                      <td className="py-2.5 pr-3 text-right text-xs text-dim tabular-nums">{price ? `${price.input} · ${price.output}` : "no price"}</td>
                      <td className="py-2.5 pr-3 text-right tabular-nums">{full(m.runs)}</td>
                      <td className="py-2.5 pr-3 text-right tabular-nums">{full(m.promptTokens)}</td>
                      <td className="py-2.5 pr-3 text-right tabular-nums">{full(m.completionTokens)}</td>
                      <td className="py-2.5 pr-3 text-right tabular-nums">{money(m.inputCostUsd, split)}</td>
                      <td className="py-2.5 pr-3 text-right tabular-nums">{money(m.outputCostUsd, split)}</td>
                      <td className="py-2.5 text-right font-semibold tabular-nums">{money(m.costUsd, m.costUsd > 0)}</td>
                    </tr>
                  );
                })}
                <SubtotalRow label={`${provider.label} total`} totals={provider} />
              </tbody>
            );
          })}
          <tfoot>
            <SubtotalRow label="All providers" totals={t} grand />
          </tfoot>
        </table>
      </div>
      <p className="mt-3 text-xs text-dim">
        List prices (Claude Haiku 5.5: prompts up to 100K tokens). An estimate: discounts, cached tokens and taxes are not counted, so your provider&apos;s bill is the
        exact number.{t.unpricedRuns > 0 && ` ${t.unpricedRuns} answer${t.unpricedRuns === 1 ? "" : "s"} from a model with no price are not in the cost.`}
      </p>
    </section>
  );
}

function SubtotalRow({ label, totals, grand = false }: { label: string; totals: UsageTotals; grand?: boolean }) {
  const has = totals.costUsd > 0;
  return (
    <tr className={grand ? "bg-indigo-50/70 text-[15px] font-extrabold" : "bg-slate-50/80 font-bold"}>
      <td className="py-2.5 pr-3 pl-2" colSpan={2}>{label}</td>
      <td className="py-2.5 pr-3 text-right tabular-nums">{full(totals.runs)}</td>
      <td className="py-2.5 pr-3 text-right tabular-nums">{full(totals.promptTokens)}</td>
      <td className="py-2.5 pr-3 text-right tabular-nums">{full(totals.completionTokens)}</td>
      <td className="py-2.5 pr-3 text-right tabular-nums">{has ? formatUsd(totals.inputCostUsd) : "-"}</td>
      <td className="py-2.5 pr-3 text-right tabular-nums">{has ? formatUsd(totals.outputCostUsd) : "-"}</td>
      <td className="py-2.5 pr-2 text-right tabular-nums">{has ? formatUsd(totals.costUsd) : "-"}</td>
    </tr>
  );
}

function ShareRow({ group, total, colour }: { group: UsageGroup; total: number; colour: string }) {
  const share = total ? (group.tokens / total) * 100 : 0;
  return (
    <li className="text-sm">
      <div className="flex items-center justify-between gap-2">
        <span className="flex min-w-0 items-center gap-2 font-semibold">
          <span aria-hidden className="size-2.5 shrink-0 rounded-full" style={{ background: colour }} />
          <span className="truncate">{group.label}</span>
        </span>
        <span className="shrink-0 text-xs text-dim tabular-nums">
          {share.toFixed(0)}% · {full(group.runs)} answers
        </span>
      </div>
    </li>
  );
}

/** The provider and model the assistant uses now, with the way to change it. */
function CurrentModel({ current, loading }: { current: { provider: AiProviderId; model: string } | null; loading: boolean }) {
  const style = PROVIDER_STYLE[current?.provider ?? "unknown"];
  return (
    <section className="panel card3d rise relative mb-6 overflow-hidden p-5 sm:p-6">
      <div aria-hidden className="absolute inset-0 bg-gradient-to-br from-indigo-50/80 via-white to-teal-50/80" />
      <div className="relative flex flex-wrap items-center gap-4">
        <span className={`relative grid size-14 shrink-0 place-items-center rounded-2xl bg-gradient-to-br text-white shadow-lg ${style.ring}`}>
          <span aria-hidden className="ping-ring absolute inset-0 rounded-2xl bg-white/30" />
          <Sparkles aria-hidden className="relative size-7" />
        </span>
        <div className="min-w-0 flex-1">
          <p className="text-xs font-bold tracking-[0.14em] text-indigo-700 uppercase">The assistant uses now</p>
          {loading ? (
            <p className="mt-1 text-lg font-bold text-slate-400">Loading...</p>
          ) : current ? (
            <p className="mt-0.5 flex flex-wrap items-center gap-x-3 gap-y-1">
              <span className="text-xl font-extrabold sm:text-2xl">{PROVIDER_LABEL[current.provider]}</span>
              <span className={`rounded-full px-2.5 py-1 font-mono text-[13px] font-semibold ring-1 ${style.pill}`}>{current.model}</span>
            </p>
          ) : (
            <p className="mt-1 text-lg font-bold">Could not read the setting</p>
          )}
          <p className="mt-1 text-[13px] text-dim">The API keys stay on the server and are never shown here.</p>
        </div>
        <Link
          href="/settings"
          className="inline-flex min-h-10 items-center gap-2 rounded-xl border border-edge bg-white px-4 text-sm font-semibold text-slate-700 shadow-sm transition hover:-translate-y-0.5 hover:border-indigo-300 hover:text-indigo-700"
        >
          <Settings2 aria-hidden className="size-4" />
          Change model
        </Link>
      </div>
    </section>
  );
}

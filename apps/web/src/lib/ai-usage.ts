/**
 * Sums the language-model use of the agent runs for the AI usage page: by provider, by model, by channel and by day.
 * Pure functions (no browser, no database), so they are checked in scripts/check-live-mappers.mts.
 */
import type { AiProviderId, AiUsageRow } from "@/types/dashboard";

/** The provider of a run. Runs saved before the provider was recorded are told apart by the model's name when it is known. */
export function providerOf(provider: string | null | undefined, model: string | null | undefined): AiProviderId | null {
  if (provider === "openai" || provider === "anthropic") return provider;
  const name = (model ?? "").toLowerCase();
  if (name.startsWith("claude")) return "anthropic";
  if (/^(gpt|o\d|chatgpt|text-)/.test(name)) return "openai";
  return null;
}

export const PROVIDER_LABEL: Record<AiProviderId | "unknown", string> = { openai: "OpenAI", anthropic: "Claude (Anthropic)", unknown: "Not recorded" };

/**
 * List prices in US dollars per million tokens (input, output). The same table is in apps/api/app/agent/llm.py (PRICE_PER_MILLION).
 * The cost on the page is worked out from the tokens with this table, so runs saved before a model had a price are costed too.
 * Claude Haiku 5.5 is this price for prompts up to 100K tokens (the agent's prompts are far smaller).
 */
export const MODEL_PRICES: Record<string, { input: number; output: number }> = {
  "gpt-4o-mini": { input: 0.15, output: 0.6 },
  "gpt-4o": { input: 2.5, output: 10 },
  "gpt-4.1-nano": { input: 0.1, output: 0.4 },
  "gpt-4.1-mini": { input: 0.4, output: 1.6 },
  "gpt-4.1": { input: 2, output: 8 },
  "claude-haiku-5-5": { input: 0.1, output: 0.5 },
  "claude-sonnet-5-5": { input: 2, output: 10 },
  "claude-opus-5-5": { input: 4, output: 20 },
  "claude-fable-5-2": { input: 8, output: 40 },
};

/** The price of a model, or null when it is not in the table (then the cost the run saved is used, if any). */
export function priceOf(model: string | null | undefined): { input: number; output: number } | null {
  return (model && MODEL_PRICES[model]) || null;
}

export type UsageTotals = {
  runs: number; failed: number; promptTokens: number; completionTokens: number; tokens: number;
  /** Cost of the input tokens, of the output tokens, and both (plus saved costs of models without a price). */
  inputCostUsd: number; outputCostUsd: number; costUsd: number;
  /** Runs of a model with no price and no saved cost: their tokens are not in the cost. */
  unpricedRuns: number;
};
export type UsageGroup = UsageTotals & { key: string; label: string };
export type UsageDay = { day: string; label: string; promptTokens: number; completionTokens: number; runs: number; costUsd: number };
export type UsageSummary = {
  totals: UsageTotals;
  byProvider: UsageGroup[];
  byModel: (UsageGroup & { provider: AiProviderId | "unknown" })[];
  byChannel: UsageGroup[];
  byDay: UsageDay[];
};

const empty = (): UsageTotals => ({ runs: 0, failed: 0, promptTokens: 0, completionTokens: 0, tokens: 0, inputCostUsd: 0, outputCostUsd: 0, costUsd: 0, unpricedRuns: 0 });

/** The cost of one run: from the price table, else what the run saved (not split into input and output). */
export function costOf(row: AiUsageRow): { input: number; output: number; total: number; priced: boolean } {
  const price = priceOf(row.model);
  if (price) {
    const input = (row.promptTokens * price.input) / 1_000_000;
    const output = (row.completionTokens * price.output) / 1_000_000;
    return { input, output, total: input + output, priced: true };
  }
  return { input: 0, output: 0, total: row.costUsd, priced: row.costUsd > 0 };
}

function add(into: UsageTotals, row: AiUsageRow) {
  into.runs += 1;
  into.failed += row.failed ? 1 : 0;
  into.promptTokens += row.promptTokens;
  into.completionTokens += row.completionTokens;
  into.tokens += row.promptTokens + row.completionTokens;
  const cost = costOf(row);
  into.inputCostUsd += cost.input;
  into.outputCostUsd += cost.output;
  into.costUsd += cost.total;
  into.unpricedRuns += cost.priced || row.promptTokens + row.completionTokens === 0 ? 0 : 1;
}

const CHANNEL_LABEL: Record<AiUsageRow["channel"], string> = { web: "Dashboard chat", whatsapp: "WhatsApp", incident: "Incident diagnosis" };

/** The local calendar day of a time, as YYYY-MM-DD. */
function dayKey(time: number): string {
  const d = new Date(time);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}

/** Everything the page shows, from the rows of the last `days` days (`now` is passed in, so the result does not depend on the clock). */
export function summarizeUsage(rows: AiUsageRow[], days: number, now: number): UsageSummary {
  const since = now - days * 86_400_000;
  const inRange = rows.filter((r) => Date.parse(r.at) >= since);
  const totals = empty();
  const providers = new Map<string, UsageGroup>();
  const models = new Map<string, UsageGroup & { provider: AiProviderId | "unknown" }>();
  const channels = new Map<string, UsageGroup>();

  // One bar per day, including the quiet ones, so the chart's time axis is honest.
  const byDay = new Map<string, UsageDay>();
  for (let i = days - 1; i >= 0; i--) {
    const t = now - i * 86_400_000;
    const key = dayKey(t);
    byDay.set(key, { day: key, label: new Date(t).toLocaleDateString(undefined, { month: "short", day: "numeric" }), promptTokens: 0, completionTokens: 0, runs: 0, costUsd: 0 });
  }

  for (const row of inRange) {
    add(totals, row);
    const provider = providerOf(row.provider, row.model) ?? "unknown";
    const p = providers.get(provider) ?? { key: provider, label: PROVIDER_LABEL[provider], ...empty() };
    add(p, row);
    providers.set(provider, p);

    const modelKey = row.model || "unknown";
    const m = models.get(modelKey) ?? { key: modelKey, label: row.model || "Not recorded", provider, ...empty() };
    add(m, row);
    models.set(modelKey, m);

    const c = channels.get(row.channel) ?? { key: row.channel, label: CHANNEL_LABEL[row.channel], ...empty() };
    add(c, row);
    channels.set(row.channel, c);

    const d = byDay.get(dayKey(Date.parse(row.at)));
    if (d) {
      d.promptTokens += row.promptTokens;
      d.completionTokens += row.completionTokens;
      d.runs += 1;
      d.costUsd += costOf(row).total;
    }
  }

  const biggest = (a: UsageTotals, b: UsageTotals) => b.tokens - a.tokens || b.runs - a.runs;
  return {
    totals,
    byProvider: [...providers.values()].sort(biggest),
    byModel: [...models.values()].sort(biggest),
    byChannel: [...channels.values()].sort(biggest),
    byDay: [...byDay.values()],
  };
}

/** 1234 -> "1.2K", 2_500_000 -> "2.5M". */
export function compactNumber(value: number): string {
  return new Intl.NumberFormat("en", { notation: "compact", maximumFractionDigits: 1 }).format(value);
}

/** Dollars with enough digits for small amounts ($0.0041), and "$0" for none. */
export function formatUsd(value: number): string {
  if (value === 0) return "$0";
  if (value < 0.01) return `$${value.toFixed(4)}`;
  return `$${value.toFixed(2)}`;
}

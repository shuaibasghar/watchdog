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

export type UsageTotals = { runs: number; failed: number; promptTokens: number; completionTokens: number; tokens: number; costUsd: number };
export type UsageGroup = UsageTotals & { key: string; label: string };
export type UsageDay = { day: string; label: string; promptTokens: number; completionTokens: number; runs: number; costUsd: number };
export type UsageSummary = {
  totals: UsageTotals;
  byProvider: UsageGroup[];
  byModel: (UsageGroup & { provider: AiProviderId | "unknown" })[];
  byChannel: UsageGroup[];
  byDay: UsageDay[];
};

const empty = (): UsageTotals => ({ runs: 0, failed: 0, promptTokens: 0, completionTokens: 0, tokens: 0, costUsd: 0 });

function add(into: UsageTotals, row: AiUsageRow) {
  into.runs += 1;
  into.failed += row.failed ? 1 : 0;
  into.promptTokens += row.promptTokens;
  into.completionTokens += row.completionTokens;
  into.tokens += row.promptTokens + row.completionTokens;
  into.costUsd += row.costUsd;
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
      d.costUsd += row.costUsd;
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

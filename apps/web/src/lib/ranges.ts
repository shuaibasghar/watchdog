import type { MetricRange } from "@/types/dashboard";

/** How far back each chart range goes and the gap between two points. */
export const RANGE_SETTINGS: Record<MetricRange, { minutes: number; stepMinutes: number }> = {
  "1h": { minutes: 60, stepMinutes: 1 },
  "6h": { minutes: 360, stepMinutes: 5 },
  "24h": { minutes: 1440, stepMinutes: 10 },
  "7d": { minutes: 10080, stepMinutes: 60 },
};

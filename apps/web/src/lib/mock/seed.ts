import type { MetricPoint, MetricRange } from "@/types/dashboard";

/** A small seeded random generator, so the dummy charts look the same on every load. */
export function seededRandom(seed: number): () => number {
  let a = seed;
  return () => {
    a = (a + 0x6d2b79f5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

const MINUTE = 60_000;

/** How far back each range goes and the gap between two points. */
export const RANGE_SETTINGS: Record<MetricRange, { minutes: number; stepMinutes: number }> = {
  "1h": { minutes: 60, stepMinutes: 1 },
  "6h": { minutes: 360, stepMinutes: 5 },
  "24h": { minutes: 1440, stepMinutes: 10 },
  "7d": { minutes: 10080, stepMinutes: 60 },
};

export type MetricProfile = {
  seed: number;
  cpu: number;
  ram: number;
  disk: number;
  responseMs: number;
  /** Normal requests per second. */
  rps: number;
  /** The site stopped answering this many minutes ago (response is empty from then on). */
  downForMinutes?: number;
  /** Traffic has been about 12 times higher for this many minutes (a suspected attack). */
  spikeForMinutes?: number;
};

const clamp = (value: number) => Math.min(100, Math.max(0, value));

/**
 * A random number between 0 and 1 that depends only on the site, the minute and the channel.
 * A point therefore keeps its value when the chart is fetched again, so a live chart only adds
 * new points on the right instead of re-rolling the whole line.
 */
function noise(seed: number, at: number, channel: number): number {
  return seededRandom((seed * 1_000_003) ^ (Math.floor(at / MINUTE) * 31 + channel * 7919))();
}

export function buildMetrics(profile: MetricProfile, range: MetricRange, now: number): MetricPoint[] {
  const { minutes, stepMinutes } = RANGE_SETTINGS[range];
  const points: MetricPoint[] = [];
  const count = Math.floor(minutes / stepMinutes);
  // Snap to a step boundary so every site (and every reload) gets the same timestamps.
  const end = Math.floor(now / (stepMinutes * MINUTE)) * stepMinutes * MINUTE;
  const nowMinute = Math.floor(now / MINUTE);

  for (let i = count; i >= 0; i--) {
    const minutesAgo = i * stepMinutes;
    const at = end - minutesAgo * MINUTE;
    const r = (channel: number) => noise(profile.seed, at, channel);
    // A slow daily wave plus noise, so the lines look like a real server.
    const wave = Math.sin((at / MINUTE / 1440) * Math.PI * 2);
    const ago = nowMinute - Math.floor(at / MINUTE);
    const down = profile.downForMinutes !== undefined && ago <= profile.downForMinutes;
    const spike = profile.spikeForMinutes !== undefined && ago <= profile.spikeForMinutes;

    points.push({
      at,
      cpu: clamp(profile.cpu + wave * 12 + (r(1) - 0.5) * 14 + (r(2) > 0.97 ? 25 : 0) + (spike ? 22 : 0)),
      cpuSteal: clamp(r(3) * 2.5),
      cpuIowait: clamp(r(4) * 4 + (r(5) > 0.96 ? 10 : 0)),
      ram: clamp(profile.ram + wave * 4 + (r(6) - 0.5) * 3),
      // Disk fills up slowly: a little higher now than at the start of the range.
      disk: clamp(profile.disk - (minutesAgo / 10080) * 3 + (r(7) - 0.5) * 0.3),
      responseMs: down
        ? null
        : Math.max(20, Math.round(profile.responseMs * (1 + (r(8) - 0.5) * 0.6 + (r(9) > 0.98 ? 2 : 0) + (spike ? 3 : 0)))),
      rps: down ? 0 : Math.max(0, Math.round(profile.rps * (1 + wave * 0.3 + (r(10) - 0.5) * 0.4) * (spike ? 12 : 1))),
    });
  }
  return points;
}

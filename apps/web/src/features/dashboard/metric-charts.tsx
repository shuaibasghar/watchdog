"use client";

import { CartesianGrid, Line, LineChart, ReferenceArea, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import type { MetricPoint, MetricRange } from "@/types/dashboard";

type Series = { key: keyof MetricPoint; label: string; color: string };

const CHARTS: { title: string; unit: string; max?: number; series: Series[] }[] = [
  {
    title: "CPU",
    unit: "%",
    max: 100,
    series: [
      { key: "cpu", label: "CPU", color: "#2563eb" },
      { key: "cpuSteal", label: "Steal", color: "#d97706" },
      { key: "cpuIowait", label: "I/O wait", color: "#9333ea" },
    ],
  },
  { title: "Memory", unit: "%", max: 100, series: [{ key: "ram", label: "RAM", color: "#16a34a" }] },
  { title: "Disk", unit: "%", max: 100, series: [{ key: "disk", label: "Disk", color: "#0891b2" }] },
  { title: "Response time", unit: " ms", series: [{ key: "responseMs", label: "Reply", color: "#db2777" }] },
  {
    title: "Requests per minute",
    unit: " /min",
    // One path taking nearly all of the requests, at a high rate, is what polling looks like.
    series: [
      { key: "requestsPerMin", label: "All requests", color: "#0ea5e9" },
      { key: "topPathPerMin", label: "Busiest path", color: "#f97316" },
    ],
  },
];

function tickLabel(range: MetricRange) {
  const options: Intl.DateTimeFormatOptions =
    range === "7d" ? { weekday: "short", hour: "2-digit" } : { hour: "2-digit", minute: "2-digit" };
  return (at: number) => new Date(at).toLocaleString(undefined, options);
}

/** When an incident was open. `resolvedAt` is null while it is still open. */
export type IncidentSpan = { id: string; openedAt: string; resolvedAt: string | null };

const axisTick = { fontSize: 11, fill: "currentColor", opacity: 0.6 };

const REQUEST_KEYS: (keyof MetricPoint)[] = ["requestsPerMin", "topPathPerMin"];

/** Whether a chart has anything to draw. Request counts only count when something was requested; for the rest a 0 is a value. */
function hasData(chart: { series: Series[] }, points: MetricPoint[]) {
  return chart.series.some((s) =>
    points.some((p) => {
      const value = p[s.key];
      return value !== null && value !== undefined && (!REQUEST_KEYS.includes(s.key) || Number(value) > 0);
    }),
  );
}

/** Small line charts for one site. A gap in the response line means the site did not answer. */
export function MetricCharts({
  points,
  range,
  incidents = [],
}: {
  points: MetricPoint[];
  range: MetricRange;
  incidents?: IncidentSpan[];
}) {
  const first = points[0]?.at ?? 0;
  const last = points[points.length - 1]?.at ?? 0;
  // Only incidents that overlap the visible range are drawn, cut to its edges.
  const spans = incidents
    .map((i) => {
      const opened = Date.parse(i.openedAt);
      const closed = i.resolvedAt ? Date.parse(i.resolvedAt) : null;
      return { id: i.id, opened, closed, from: Math.max(opened, first), to: Math.min(closed ?? last, last) };
    })
    .filter((span) => span.to > span.from);

  return (
    <div className="grid gap-4 lg:grid-cols-2">
      {CHARTS.filter((chart) => hasData(chart, points)).map((chart) => (
        <section key={chart.title} className="rounded-2xl border border-foreground/15 p-4">
          <h3 className="mb-2 text-sm font-medium">{chart.title}</h3>
          <div className="h-52">
            <ResponsiveContainer width="100%" height="100%">
              <LineChart data={points} margin={{ top: 4, right: 8, bottom: 0, left: -16 }}>
                <CartesianGrid stroke="currentColor" strokeOpacity={0.1} vertical={false} />
                <XAxis
                  dataKey="at"
                  type="number"
                  scale="time"
                  domain={["dataMin", "dataMax"]}
                  tickFormatter={tickLabel(range)}
                  tick={axisTick}
                  stroke="currentColor"
                  strokeOpacity={0.2}
                  minTickGap={40}
                />
                <YAxis
                  domain={chart.max ? [0, chart.max] : [0, "auto"]}
                  tick={axisTick}
                  stroke="currentColor"
                  strokeOpacity={0.2}
                />
                <Tooltip
                  labelFormatter={(at) => new Date(Number(at)).toLocaleString()}
                  formatter={(value, name) => [
                    value === null || value === undefined ? "no answer" : `${Math.round(Number(value))}${chart.unit}`,
                    name,
                  ]}
                  contentStyle={{
                    background: "var(--background)",
                    border: "1px solid rgba(128,128,128,0.3)",
                    borderRadius: 8,
                    fontSize: 12,
                  }}
                />
                {spans.map((span) => (
                  <ReferenceArea key={`band-${span.id}`} x1={span.from} x2={span.to} fill="#dc2626" fillOpacity={0.12} strokeOpacity={0} ifOverflow="hidden" />
                ))}
                {chart.title === "Response time" &&
                  spans.flatMap((span) => [
                    span.opened >= first && (
                      <ReferenceLine key={`open-${span.id}`} x={span.opened} stroke="#dc2626" strokeDasharray="4 3" label={{ value: "Opened", fontSize: 10, fill: "#dc2626", position: "insideTopRight" }} />
                    ),
                    span.closed !== null && span.closed <= last && (
                      <ReferenceLine key={`close-${span.id}`} x={span.closed} stroke="#16a34a" strokeDasharray="4 3" label={{ value: "Resolved", fontSize: 10, fill: "#16a34a", position: "insideTopLeft" }} />
                    ),
                  ])}
                {chart.series.map((s) => (
                  <Line
                    key={s.key}
                    type="monotone"
                    dataKey={s.key}
                    name={s.label}
                    stroke={s.color}
                    dot={false}
                    strokeWidth={1.75}
                    isAnimationActive={false}
                    connectNulls={false}
                  />
                ))}
              </LineChart>
            </ResponsiveContainer>
          </div>
          {chart.title === "Response time" && spans.length > 0 && (
            <p className="mt-2 flex items-center gap-1.5 text-xs opacity-70">
              <span aria-hidden className="size-2 rounded-sm bg-red-600/40" />
              Red band: an incident was open
            </p>
          )}
          {chart.series.length > 1 && (
            <p className="mt-2 flex flex-wrap gap-3 text-xs opacity-70">
              {chart.series.map((s) => (
                <span key={s.key} className="inline-flex items-center gap-1.5">
                  <span aria-hidden className="size-2 rounded-full" style={{ background: s.color }} />
                  {s.label}
                </span>
              ))}
            </p>
          )}
        </section>
      ))}
      {!hasData(CHARTS[CHARTS.length - 1], points) && points.length > 0 && (
        <p className="rounded-2xl border border-dashed border-foreground/15 p-4 text-sm opacity-70 lg:col-span-2">
          No request counts yet. They appear when the collector reads the web server&apos;s access log (set CADDY_LOG_PATH or NGINX_ACCESS_LOG).
        </p>
      )}
    </div>
  );
}

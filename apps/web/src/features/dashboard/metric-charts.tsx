"use client";

import { CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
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
];

function tickLabel(range: MetricRange) {
  const options: Intl.DateTimeFormatOptions =
    range === "7d" ? { weekday: "short", hour: "2-digit" } : { hour: "2-digit", minute: "2-digit" };
  return (at: number) => new Date(at).toLocaleString(undefined, options);
}

const axisTick = { fontSize: 11, fill: "currentColor", opacity: 0.6 };

/** Four small line charts for one site. A gap in the response line means the site did not answer. */
export function MetricCharts({ points, range }: { points: MetricPoint[]; range: MetricRange }) {
  return (
    <div className="grid gap-4 lg:grid-cols-2">
      {CHARTS.map((chart) => (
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
    </div>
  );
}

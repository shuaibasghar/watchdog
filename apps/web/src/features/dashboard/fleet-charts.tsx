"use client";

import { useQueries } from "@tanstack/react-query";
import { Bar, BarChart, CartesianGrid, Legend, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { backend } from "@/lib/backend";
import { LoadError, Loading } from "@/components/ui/query-state";
import { useIncidents, useSites } from "./hooks";

const COLORS = ["#00f0ff", "#ff2d95", "#ffb020", "#00ff9d", "#a78bfa"];
const axisTick = { fontSize: 11, fill: "#8b9bb4" };
const tooltipStyle = {
  background: "rgba(8,13,22,0.96)",
  border: "1px solid rgba(0,240,255,0.25)",
  borderRadius: 10,
  fontSize: 12,
  color: "#e8f0ff",
};
const DAY_MS = 86_400_000;
const DAYS_SHOWN = 7;

type ChartState = { loading: boolean; error: boolean; empty: boolean; onRetry: () => void };

/** A chart tile that shows its own loading, error and empty message instead of an empty box. */
function ChartCard({ title, note, state, children }: { title: string; note?: string; state: ChartState; children: React.ReactNode }) {
  return (
    <section className="panel p-5">
      <h3 className="text-[13px] font-semibold text-dim">{title}</h3>
      {note && <p className="mb-2 text-xs text-slate-500">{note}</p>}
      <div className="mt-2 h-56">
        {state.loading ? (
          <Loading label="Loading chart..." />
        ) : state.error ? (
          <LoadError message="Could not load this chart." onRetry={state.onRetry} />
        ) : state.empty ? (
          <p className="py-16 text-center text-sm opacity-60">No data yet.</p>
        ) : (
          children
        )}
      </div>
    </section>
  );
}

/** Charts that compare all verified sites: response time, current load, and incidents per day. */
export function FleetCharts() {
  const sitesQuery = useSites();
  const incidentsQuery = useIncidents();
  const sites = sitesQuery.data ?? [];
  const incidents = incidentsQuery.data ?? [];
  const verified = sites.filter((s) => s.ownership === "active");

  // TODO(real API): one request for all sites instead of one per site.
  const series = useQueries({
    queries: verified.map((site) => ({
      queryKey: ["dash", "metrics", site.id, "6h"],
      queryFn: () => backend.getMetrics(site.id, "6h"),
      refetchInterval: 10_000,
    })),
  });

  if (sitesQuery.isSuccess && verified.length === 0) return null;

  // One row per timestamp with one column per site, which is the shape the line chart wants.
  const seriesPending = series.some((q) => q.isPending);
  const seriesError = series.some((q) => q.isError);
  const rows = new Map<number, Record<string, number | null>>();
  verified.forEach((site, index) => {
    for (const point of series[index]?.data ?? []) {
      const row = rows.get(point.at) ?? { at: point.at };
      row[site.name] = point.responseMs;
      rows.set(point.at, row);
    }
  });
  const responseRows = [...rows.values()].sort((a, b) => Number(a.at) - Number(b.at));

  const load = verified.map((s) => ({
    name: s.name,
    CPU: s.latest?.cpu ?? 0,
    Memory: s.latest?.ram ?? 0,
    Disk: s.latest?.disk ?? 0,
  }));

  const today = new Date().setHours(0, 0, 0, 0);
  const perDay = Array.from({ length: DAYS_SHOWN }, (_, i) => {
    const start = today - (DAYS_SHOWN - 1 - i) * DAY_MS;
    const inDay = incidents.filter((inc) => {
      const opened = Date.parse(inc.openedAt);
      return opened >= start && opened < start + DAY_MS;
    });
    return {
      day: new Date(start).toLocaleDateString(undefined, { weekday: "short" }),
      Critical: inDay.filter((inc) => inc.severity === "critical").length,
      Warning: inDay.filter((inc) => inc.severity === "warning").length,
    };
  });

  return (
    <div className="mb-8 grid gap-4 xl:grid-cols-3">
      <ChartCard
        title="Response time"
        note="Last 6 hours. A gap means the site did not answer."
        state={{
          loading: sitesQuery.isPending || seriesPending,
          error: sitesQuery.isError || seriesError,
          empty: responseRows.length === 0,
          onRetry: () => {
            void sitesQuery.refetch();
            series.forEach((q) => void q.refetch());
          },
        }}
      >
        <ResponsiveContainer width="100%" height="100%">
          <LineChart data={responseRows} margin={{ top: 4, right: 8, bottom: 0, left: -16 }}>
            <CartesianGrid stroke="rgba(0,240,255,0.08)" vertical={false} />
            <XAxis
              dataKey="at"
              type="number"
              scale="time"
              domain={["dataMin", "dataMax"]}
              tickFormatter={(at: number) => new Date(at).toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" })}
              tick={axisTick}
              stroke="currentColor"
              strokeOpacity={0.2}
              minTickGap={40}
            />
            <YAxis tick={axisTick} stroke="rgba(0,240,255,0.18)" unit=" ms" width={56} />
            <Tooltip
              labelFormatter={(at) => new Date(Number(at)).toLocaleString()}
              formatter={(value, name) => [value == null ? "no answer" : `${Math.round(Number(value))} ms`, name]}
              contentStyle={tooltipStyle}
            />
            <Legend wrapperStyle={{ fontSize: 11, color: "#8b9bb4" }} />
            {verified.map((site, index) => (
              <Line
                key={site.id}
                type="monotone"
                dataKey={site.name}
                stroke={COLORS[index % COLORS.length]}
                dot={false}
                strokeWidth={2.25}
                isAnimationActive={false}
                connectNulls={false}
              />
            ))}
          </LineChart>
        </ResponsiveContainer>
      </ChartCard>

      <ChartCard
        title="Current load"
        note="Newest CPU, memory and disk for each site."
        state={{ loading: sitesQuery.isPending, error: sitesQuery.isError, empty: load.length === 0, onRetry: () => void sitesQuery.refetch() }}
      >
        <ResponsiveContainer width="100%" height="100%">
          <BarChart data={load} margin={{ top: 4, right: 8, bottom: 0, left: -16 }}>
            <CartesianGrid stroke="rgba(0,240,255,0.08)" vertical={false} />
            <XAxis dataKey="name" tick={axisTick} stroke="rgba(0,240,255,0.18)" />
            <YAxis domain={[0, 100]} tick={axisTick} stroke="rgba(0,240,255,0.18)" unit="%" width={48} />
            <Tooltip formatter={(value) => `${Math.round(Number(value))}%`} contentStyle={tooltipStyle} cursor={{ fill: "rgba(0,240,255,0.06)" }} />
            <Legend wrapperStyle={{ fontSize: 11, color: "#8b9bb4" }} />
            <Bar dataKey="CPU" fill="#3b82f6" radius={[6, 6, 2, 2]} isAnimationActive={false} />
            <Bar dataKey="Memory" fill="#ff2d95" radius={[6, 6, 2, 2]} isAnimationActive={false} />
            <Bar dataKey="Disk" fill="#00f0ff" radius={[6, 6, 2, 2]} isAnimationActive={false} />
          </BarChart>
        </ResponsiveContainer>
      </ChartCard>

      <ChartCard
        title="Incidents"
        note="Opened per day, last 7 days."
        state={{ loading: incidentsQuery.isPending, error: incidentsQuery.isError, empty: false, onRetry: () => void incidentsQuery.refetch() }}
      >
        <ResponsiveContainer width="100%" height="100%">
          <BarChart data={perDay} margin={{ top: 4, right: 8, bottom: 0, left: -16 }}>
            <CartesianGrid stroke="rgba(0,240,255,0.08)" vertical={false} />
            <XAxis dataKey="day" tick={axisTick} stroke="rgba(0,240,255,0.18)" />
            <YAxis allowDecimals={false} tick={axisTick} stroke="rgba(0,240,255,0.18)" />
            <Tooltip contentStyle={tooltipStyle} cursor={{ fill: "rgba(0,240,255,0.06)" }} />
            <Legend wrapperStyle={{ fontSize: 11, color: "#8b9bb4" }} />
            <Bar dataKey="Critical" stackId="a" fill="#ff3b5c" isAnimationActive={false} />
            <Bar dataKey="Warning" stackId="a" fill="#ffb020" radius={[6, 6, 0, 0]} isAnimationActive={false} />
          </BarChart>
        </ResponsiveContainer>
      </ChartCard>
    </div>
  );
}

"use client";

import { useQueries } from "@tanstack/react-query";
import { Bar, BarChart, CartesianGrid, Legend, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import * as backend from "@/lib/mock/db";
import { LoadError, Loading } from "@/components/ui/query-state";
import { useIncidents, useSites } from "./hooks";

const COLORS = ["#2563eb", "#db2777", "#16a34a", "#d97706", "#9333ea"];
const axisTick = { fontSize: 11, fill: "currentColor", opacity: 0.6 };
const tooltipStyle = {
  background: "var(--background)",
  border: "1px solid rgba(128,128,128,0.3)",
  borderRadius: 8,
  fontSize: 12,
};
const DAY_MS = 86_400_000;
const DAYS_SHOWN = 7;

type ChartState = { loading: boolean; error: boolean; empty: boolean; onRetry: () => void };

/** A chart tile that shows its own loading, error and empty message instead of an empty box. */
function ChartCard({ title, note, state, children }: { title: string; note?: string; state: ChartState; children: React.ReactNode }) {
  return (
    <section className="rounded-2xl border border-foreground/15 p-4">
      <h3 className="text-sm font-medium">{title}</h3>
      {note && <p className="mb-2 text-xs opacity-60">{note}</p>}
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
            <CartesianGrid stroke="currentColor" strokeOpacity={0.1} vertical={false} />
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
            <YAxis tick={axisTick} stroke="currentColor" strokeOpacity={0.2} unit=" ms" width={56} />
            <Tooltip
              labelFormatter={(at) => new Date(Number(at)).toLocaleString()}
              formatter={(value, name) => [value == null ? "no answer" : `${Math.round(Number(value))} ms`, name]}
              contentStyle={tooltipStyle}
            />
            <Legend wrapperStyle={{ fontSize: 12 }} />
            {verified.map((site, index) => (
              <Line
                key={site.id}
                type="monotone"
                dataKey={site.name}
                stroke={COLORS[index % COLORS.length]}
                dot={false}
                strokeWidth={1.75}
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
            <CartesianGrid stroke="currentColor" strokeOpacity={0.1} vertical={false} />
            <XAxis dataKey="name" tick={axisTick} stroke="currentColor" strokeOpacity={0.2} />
            <YAxis domain={[0, 100]} tick={axisTick} stroke="currentColor" strokeOpacity={0.2} unit="%" width={48} />
            <Tooltip formatter={(value) => `${Math.round(Number(value))}%`} contentStyle={tooltipStyle} cursor={{ fill: "rgba(128,128,128,0.1)" }} />
            <Legend wrapperStyle={{ fontSize: 12 }} />
            <Bar dataKey="CPU" fill="#2563eb" radius={[3, 3, 0, 0]} isAnimationActive={false} />
            <Bar dataKey="Memory" fill="#16a34a" radius={[3, 3, 0, 0]} isAnimationActive={false} />
            <Bar dataKey="Disk" fill="#0891b2" radius={[3, 3, 0, 0]} isAnimationActive={false} />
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
            <CartesianGrid stroke="currentColor" strokeOpacity={0.1} vertical={false} />
            <XAxis dataKey="day" tick={axisTick} stroke="currentColor" strokeOpacity={0.2} />
            <YAxis allowDecimals={false} tick={axisTick} stroke="currentColor" strokeOpacity={0.2} />
            <Tooltip contentStyle={tooltipStyle} cursor={{ fill: "rgba(128,128,128,0.1)" }} />
            <Legend wrapperStyle={{ fontSize: 12 }} />
            <Bar dataKey="Critical" stackId="a" fill="#dc2626" isAnimationActive={false} />
            <Bar dataKey="Warning" stackId="a" fill="#d97706" radius={[3, 3, 0, 0]} isAnimationActive={false} />
          </BarChart>
        </ResponsiveContainer>
      </ChartCard>
    </div>
  );
}

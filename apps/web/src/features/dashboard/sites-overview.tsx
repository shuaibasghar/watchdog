"use client";

import Link from "next/link";
import { Plus } from "lucide-react";
import { Card, StatCard, buttonClass } from "@/components/ui/card";
import { Tilt } from "@/components/ui/tilt";
import { Empty, LoadError, Loading } from "@/components/ui/query-state";
import { SiteStatusBadge } from "@/components/ui/status-badge";
import { formatPercent } from "@/lib/format";
import { useNow } from "@/lib/use-now";
import type { Site } from "@/types/dashboard";
import { ActivityFeed } from "./activity-feed";
import { PendingCard } from "./approvals-view";
import { FleetCharts } from "./fleet-charts";
import { useCommands, useSites } from "./hooks";
import { LiveIndicator } from "./live-indicator";
import { ScanButton } from "./scan-button";
import { CollectorLine, IncidentCallout, SiteFacts } from "./site-facts";

export function SitesOverview() {
  const sites = useSites();
  const list = sites.data ?? [];
  const now = useNow(1000);

  const count = (status: Site["status"]) => list.filter((s) => s.status === status).length;
  // While loading, a dash is shown instead of a misleading 0.
  const show = (value: number) => (sites.isSuccess ? value : "-");
  const needsAttention = count("down") + count("degraded") + count("unknown");
  const openIncidents = list.reduce((sum, s) => sum + s.openIncidents, 0);

  return (
    <>
      <Hero
        list={list}
        ready={sites.isSuccess}
        needsAttention={needsAttention}
        action={
          <div className="flex flex-wrap items-center gap-3">
            <LiveIndicator
              updatedAt={sites.dataUpdatedAt}
              failed={sites.isError}
              paused={sites.fetchStatus === "paused"}
            />
            {list.some((s) => s.ownership === "active") && <ScanButton />}
            <Link href="/sites/new" className={buttonClass}>
              <Plus aria-hidden className="size-4" strokeWidth={2.6} />
              Add site
            </Link>
          </div>
        }
      />

      <div className="mb-6 grid grid-cols-2 gap-3 sm:grid-cols-3 xl:grid-cols-5 [&>*:last-child]:col-span-2 sm:[&>*:last-child]:col-span-1">
        <StatCard tone="up" label="Up" value={show(count("up"))} hint={sites.isSuccess ? `of ${list.length} sites` : undefined} />
        <StatCard tone="down" active={count("down") > 0} label="Down" value={show(count("down"))} hint="critical" />
        <StatCard tone="degraded" active={count("degraded") > 0} label="Degraded" value={show(count("degraded"))} hint="slow" />
        <StatCard tone="unknown" active={count("unknown") > 0} label="Unknown" value={show(count("unknown"))} hint="collector offline" />
        <StatCard tone="incidents" active={openIncidents > 0} label="Open incidents" value={show(openIncidents)} hint="need attention" />
      </div>
      {sites.isError && !sites.data && <LoadError onRetry={() => sites.refetch()} />}

      <ApprovalsTile />

      <FleetCharts />

      <h2 className="mb-4 flex items-center gap-2.5 text-lg font-bold">
        Sites
        {sites.isSuccess && needsAttention > 0 && (
          <span className="rounded-full bg-neon-red/15 px-2.5 py-0.5 text-xs font-semibold text-neon-red">{needsAttention} need attention</span>
        )}
      </h2>
      {sites.isPending && <Loading label="Loading your sites..." />}
      {sites.isSuccess && list.length === 0 && (
        <Empty>You have no sites yet. Add your first website and prove you own it with a DNS record.</Empty>
      )}
      <ul className="grid gap-4 [grid-template-columns:repeat(auto-fill,minmax(min(100%,320px),1fr))]">
        {list.map((site, index) => (
          <li key={site.id} className="rise" style={{ animationDelay: `${index * 70}ms` }}>
            <SiteCard site={site} now={now} />
          </li>
        ))}
      </ul>

      <div className="mt-8">
        <ActivityFeed />
      </div>
    </>
  );
}

/**
 * The top of the home page: a greeting with one plain sentence about the fleet, and a 3D globe that turns, with one satellite
 * per site circling it (green up, amber slow, red down, grey unknown).
 */
function Hero({ list, ready, needsAttention, action }: { list: Site[]; ready: boolean; needsAttention: number; action: React.ReactNode }) {
  const hour = new Date().getHours();
  const greeting = hour < 12 ? "Good morning" : hour < 18 ? "Good afternoon" : "Good evening";
  const sentence = !ready
    ? "Checking your sites..."
    : list.length === 0
      ? "Add your first website and WatchDog starts watching it."
      : needsAttention === 0
        ? `All ${list.length} site${list.length === 1 ? " is" : "s are"} healthy. WatchDog keeps watching.`
        : `${needsAttention} of ${list.length} site${list.length === 1 ? "" : "s"} need${needsAttention === 1 ? "s" : ""} your attention.`;
  const dot = (s: Site) => ({ up: "#10b981", degraded: "#f59e0b", down: "#ef4444" } as Record<string, string>)[s.status] ?? "#94a3b8";

  return (
    <section className="panel card3d rise relative mb-6 overflow-hidden rounded-3xl p-5 sm:p-6 lg:px-8 lg:py-7">
      <div aria-hidden className="absolute inset-0 bg-gradient-to-br from-indigo-50 via-white to-teal-50" />
      <div aria-hidden className="blob absolute -right-10 -bottom-24 size-72 bg-indigo-200/50" />
      <div className="relative grid items-center gap-4 md:grid-cols-[minmax(0,1fr)_auto]">
        <div className="min-w-0">
          <p suppressHydrationWarning className="text-xs font-bold tracking-[0.2em] text-indigo-600 uppercase">{greeting} · mission control</p>
          <h1 className="mt-2 bg-gradient-to-r from-slate-900 via-indigo-800 to-teal-700 bg-clip-text text-[28px] leading-tight font-extrabold tracking-tight text-transparent sm:text-3xl lg:text-4xl">
            Your sites, watched live
          </h1>
          <p className="mt-2 text-base text-slate-600" aria-live="polite">{sentence}</p>
          <div className="mt-5">{action}</div>
        </div>

        <svg viewBox="0 0 200 200" className="mx-auto hidden size-40 shrink-0 sm:block lg:size-48" role="img" aria-label={`${list.length} sites shown circling a globe`}>
          <defs>
            <radialGradient id="globe" cx="0.35" cy="0.3" r="0.8">
              <stop offset="0" stopColor="#ffffff" />
              <stop offset="0.45" stopColor="#c7d2fe" />
              <stop offset="1" stopColor="#4f46e5" />
            </radialGradient>
            <clipPath id="globe-clip">
              <circle cx="100" cy="100" r="52" />
            </clipPath>
          </defs>
          <ellipse cx="100" cy="182" rx="56" ry="7" fill="rgba(15,23,42,0.08)" />
          <circle cx="100" cy="100" r="52" fill="url(#globe)" />
          {/* Meridians that slide by, so the globe seems to turn. */}
          <g clipPath="url(#globe-clip)" fill="none" stroke="rgba(255,255,255,0.55)" strokeWidth="1.2">
            <g className="float-a">
              {[-40, -20, 0, 20, 40].map((x) => (
                <ellipse key={x} cx={100 + x} cy="100" rx={14} ry="52" />
              ))}
            </g>
            {[70, 88, 106, 124].map((y) => (
              <line key={y} x1="40" x2="160" y1={y} y2={y} />
            ))}
          </g>
          {/* The orbit and one satellite per site. */}
          <ellipse cx="100" cy="100" rx="86" ry="30" fill="none" stroke="rgba(79,70,229,0.25)" strokeDasharray="3 5" transform="rotate(-18 100 100)" />
          <g className="spin-slow" style={{ transformOrigin: "100px 100px" }}>
            {(list.length ? list : [null]).slice(0, 8).map((s, i, all) => {
              const angle = (i / all.length) * Math.PI * 2;
              const x = 100 + Math.cos(angle) * 82;
              const y = 100 + Math.sin(angle) * 82;
              return (
                <g key={s?.id ?? "none"}>
                  <circle cx={x} cy={y} r="9" fill="#ffffff" stroke="rgba(15,23,42,0.08)" />
                  <circle cx={x} cy={y} r="5" fill={s ? dot(s) : "#cbd5e1"} />
                </g>
              );
            })}
          </g>
        </svg>
      </div>
    </section>
  );
}

/** Requests waiting for the owner, answered right here without opening the approvals page. */
function ApprovalsTile() {
  const commands = useCommands();
  const waiting = (commands.data ?? []).filter((c) => c.status === "pending_approval");

  if (commands.isPending) return null;
  if (commands.isError) {
    return (
      <Card className="mb-6">
        <LoadError message="Could not load approval requests." onRetry={() => commands.refetch()} />
      </Card>
    );
  }
  if (waiting.length === 0) return null;

  return (
    <section className="mb-6" aria-label="Waiting for your approval">
      <h2 className="mb-3 text-lg font-semibold">
        Waiting for you <span className="text-sm font-normal opacity-60">({waiting.length})</span>
      </h2>
      <ul className="space-y-3">
        {waiting.map((command) => (
          <li key={command.id}>
            <PendingCard command={command} />
          </li>
        ))}
      </ul>
    </section>
  );
}

function SiteCard({ site, now }: { site: Site; now: number }) {
  const href = site.ownership === "pending" ? `/sites/new/${site.id}` : `/sites/${site.id}`;

  return (
    // The whole card opens the site (the title link stretches over it); the diagnosis link sits above it.
    <Tilt max={5} className={`panel rise lift relative h-full p-5 ${cardEdge(site)}`}>
      <div className="flex items-start justify-between gap-2">
        <span aria-hidden className="pop grid size-11 shrink-0 place-items-center rounded-2xl bg-gradient-to-br from-indigo-500 to-teal-500 text-base font-extrabold text-white shadow-[0_8px_18px_-6px_rgba(79,70,229,0.6)]">
          {site.name.slice(0, 1).toUpperCase()}
        </span>
        <div className="min-w-0 flex-1">
          <h3 className="truncate text-[15px] font-semibold">
            <Link href={href} className="after:absolute after:inset-0 after:rounded-2xl">
              {site.name}
            </Link>
          </h3>
          <p className="truncate font-mono text-xs text-dim">{site.hostname}</p>
        </div>
        <SiteStatusBadge status={site.status} />
      </div>

      <IncidentCallout site={site} now={now} />

      {site.ownership === "suspended" && (
        <p className="mt-4 rounded-xl border border-neon-red/30 bg-neon-red/10 p-3 text-[13px] text-neon-red">
          Paused: the DNS record that proves ownership is gone. Open the site to prove it again.
        </p>
      )}

      {site.status === "unknown" && site.ownership !== "suspended" && (
        <p className="mt-4 rounded-xl border border-dim/15 bg-dim/5 p-3 text-[13px] leading-snug text-dim">
          The collector went quiet, so WatchDog cannot see this site. It is not marked down.
        </p>
      )}

      {site.latest ? (
        <dl className="pop mt-4 grid grid-cols-4 gap-2 border-t border-edge pt-4 text-center">
          <Ring label="CPU" value={site.latest.cpu} />
          <Ring label="RAM" value={site.latest.ram} />
          <Ring label="Disk" value={site.latest.disk} />
          <Metric label="Reply" value={site.latest.responseMs === null ? "-" : `${site.latest.responseMs} ms`} />
        </dl>
      ) : (
        <p className="py-7 text-center text-[13.5px] text-dim">Verify the domain to start monitoring.</p>
      )}

      {site.ownership === "active" && (
        <div className="mt-3 space-y-1">
          <SiteFacts site={site} now={now} />
          <CollectorLine collector={site.collector} now={now} />
        </div>
      )}
    </Tilt>
  );
}

/** A ring gauge that fills up to the value, coloured by how close it is to full (the number is always written too). */
function Ring({ label, value }: { label: string; value: number | null | undefined }) {
  const pct = value === null || value === undefined ? null : Math.max(0, Math.min(100, value));
  const colour = pct === null ? "#cbd5e1" : pct >= 85 ? "#dc2626" : pct >= 70 ? "#d97706" : "#4f46e5";
  const C = 2 * Math.PI * 15;
  return (
    <div className="flex flex-col items-center">
      <svg viewBox="0 0 36 36" className="size-12 -rotate-90" aria-hidden>
        <circle cx="18" cy="18" r="15" fill="none" stroke="#e2e8f0" strokeWidth="4" />
        <circle
          cx="18" cy="18" r="15" fill="none" stroke={colour} strokeWidth="4" strokeLinecap="round"
          strokeDasharray={C} strokeDashoffset={C * (1 - (pct ?? 0) / 100)}
          style={{ transition: "stroke-dashoffset 0.9s cubic-bezier(0.2,0.8,0.2,1)" }}
        />
      </svg>
      <dd className="-mt-[34px] mb-[14px] text-[11px] font-bold tabular-nums">{formatPercent(value ?? null)}</dd>
      <dt className="text-[11px] font-semibold uppercase tracking-wide text-slate-600">{label}</dt>
    </div>
  );
}

/** The edge of a site card says how it is: a red glow when it is down, amber when something is open, calm otherwise. */
function cardEdge(site: Site): string {
  if (site.status === "down" || site.incident?.severity === "critical") return "border-neon-red/35 glow-critical";
  if (site.status === "degraded" || site.incident) return "border-neon-amber/30";
  return "";
}

function Metric({ label, value }: { label: string; value: string }) {
  return (
    <div className="flex flex-col items-center justify-end">
      <dd className="mb-[9px] text-[12px] font-bold tabular-nums">{value}</dd>
      <dt className="text-[11px] font-semibold uppercase tracking-wide text-slate-600">{label}</dt>
    </div>
  );
}

"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useState } from "react";
import { LogoMark, NavIcon, type NavIconName } from "@/components/layout/nav-icons";
import { SignOutButton } from "@/features/auth/sign-out-button";
import { useSession } from "@/features/auth/use-session";
import { ChatWidget } from "@/features/dashboard/chat-view";
import { usePendingApprovals } from "@/features/dashboard/hooks";
import { DemoBanner } from "@/features/dashboard/demo-banner";
import { LiveOps, LiveTicker } from "@/features/dashboard/live-ops";
import { useRealtimeSync } from "@/features/dashboard/use-realtime-sync";
import { useOnboarding } from "@/features/onboarding/use-onboarding";

const NAV: { href: string; label: string; icon: NavIconName }[] = [
  { href: "/", label: "Sites", icon: "sites" },
  { href: "/incidents", label: "Incidents", icon: "incidents" },
  { href: "/approvals", label: "Approvals", icon: "approvals" },
  { href: "/audit", label: "Audit log", icon: "audit" },
  { href: "/runs", label: "Agent runs", icon: "runs" },
  { href: "/whatsapp", label: "WhatsApp", icon: "whatsapp" },
  { href: "/settings", label: "Settings", icon: "settings" },
];

function isActive(pathname: string, href: string): boolean {
  if (href === "/") return pathname === "/" || pathname.startsWith("/sites");
  return pathname === href || pathname.startsWith(`${href}/`);
}

/**
 * The frame around every logged-in screen, in three parts:
 * - a floating menu on the left (a strip on top on phones);
 * - the page, under a top bar that always says what is running right now;
 * - Live Ops on the right on wide screens (a drawer opened from the top bar on smaller ones).
 */
export function AppShell({ children }: { children: React.ReactNode }) {
  useRealtimeSync();
  const pathname = usePathname();
  const { session } = useSession();
  const { tenant, profile } = useOnboarding();
  const pending = usePendingApprovals();
  // The drawer remembers the page it was opened on, so it is closed again when the page changes; Escape closes it too (HCI: an easy way out).
  const [opsOpenOn, setOpsOpenOn] = useState<string | null>(null);
  const opsOpen = opsOpenOn === pathname;
  const setOpsOpen = (open: boolean) => setOpsOpenOn(open ? pathname : null);
  useEffect(() => {
    if (!opsOpen) return;
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && setOpsOpenOn(null);
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [opsOpen]);

  const initials = (profile?.fullName ?? session?.user.email ?? "?").split(/[\s@.]+/).filter(Boolean).slice(0, 2).map((w) => w[0]?.toUpperCase()).join("");

  return (
    <div className="flex min-h-screen flex-1 flex-col md:flex-row">
      <aside className="z-30 shrink-0 md:sticky md:top-0 md:h-screen md:w-[248px] md:p-3">
        <div className="panel flex h-full flex-col gap-2 rounded-none border-x-0 border-t-0 p-3 md:rounded-3xl md:border md:p-4">
          <Link href="/" className="group flex items-center gap-3 rounded-2xl p-1.5">
            <span className="transition-transform duration-500 group-hover:rotate-[8deg] group-hover:scale-110">
              <LogoMark size={44} />
            </span>
            <span className="min-w-0">
              <span className="block bg-gradient-to-r from-indigo-700 to-teal-600 bg-clip-text text-lg font-extrabold tracking-tight text-transparent">WatchDog</span>
              <span className="block truncate text-[11px] text-dim">{tenant?.name ?? "your servers, watched"}</span>
            </span>
          </Link>

          <nav aria-label="Main" className="mt-1 flex gap-1 overflow-x-auto md:mt-4 md:flex-col">
            {NAV.map((item, index) => {
              const active = isActive(pathname, item.href);
              return (
                <Link
                  key={item.href}
                  href={item.href}
                  aria-current={active ? "page" : undefined}
                  style={{ animationDelay: `${index * 50}ms` }}
                  className={`rise group relative flex items-center gap-3 rounded-2xl px-3 py-2.5 text-sm font-semibold whitespace-nowrap transition duration-200 ${
                    active
                      ? "bg-gradient-to-r from-indigo-600 to-indigo-500 text-white shadow-[0_10px_24px_-10px_rgba(79,70,229,0.8)]"
                      : "text-slate-600 hover:translate-x-0.5 hover:bg-indigo-50 hover:text-indigo-700"
                  }`}
                >
                  <span className={`grid size-8 place-items-center rounded-xl transition ${active ? "bg-white/20" : "bg-white shadow-sm ring-1 ring-edge group-hover:ring-indigo-200"}`}>
                    <NavIcon name={item.icon} />
                  </span>
                  <span className="flex-1">{item.label}</span>
                  {item.href === "/approvals" && pending > 0 && (
                    <span className="pop-in grid min-w-5 place-items-center rounded-full bg-pink-600 px-1.5 text-[11px] font-bold text-white shadow-[0_4px_10px_-2px_rgba(219,39,119,0.6)]" aria-label={`${pending} waiting`}>
                      {pending}
                    </span>
                  )}
                </Link>
              );
            })}
          </nav>

          <div className="mt-auto hidden md:block">
            <div className="rounded-2xl bg-gradient-to-br from-indigo-50 to-teal-50 p-3 ring-1 ring-edge">
              <div className="flex items-center gap-2.5">
                <span className="grid size-9 shrink-0 place-items-center rounded-full bg-gradient-to-br from-indigo-500 to-teal-500 text-xs font-bold text-white shadow">{initials}</span>
                <div className="min-w-0 text-[13px] leading-snug">
                  <p className="truncate font-semibold">{profile?.fullName}</p>
                  <p className="truncate text-xs text-dim">{session?.user.email}</p>
                </div>
              </div>
              <div className="mt-2.5">
                <SignOutButton />
              </div>
            </div>
          </div>
        </div>
      </aside>

      <div className="flex min-w-0 flex-1">
        <div className="min-w-0 flex-1">
          {/* The top bar: what is working right now, and the way to Live Ops on smaller screens. */}
          <div className="sticky top-0 z-20 px-3 pt-3 md:px-6">
            <div className="panel flex items-center justify-between gap-3 rounded-2xl px-4 py-2.5">
              <LiveTicker />
              <button
                type="button"
                onClick={() => setOpsOpen(true)}
                aria-expanded={opsOpen}
                aria-controls="live-ops-drawer"
                className="inline-flex shrink-0 items-center gap-1.5 rounded-xl bg-indigo-50 px-3 py-1.5 text-xs font-bold text-indigo-700 ring-1 ring-indigo-200 transition hover:bg-indigo-100 xl:hidden"
              >
                <NavIcon name="live" />
                Live Ops
              </button>
            </div>
          </div>

          <main className="mx-auto w-full max-w-[1280px] min-w-0 p-3 md:px-6 md:pt-6 md:pb-12">
            <DemoBanner />
            {children}
          </main>
        </div>

        {/* Live Ops: always beside the page on wide screens. */}
        <aside className="hidden w-[340px] shrink-0 p-3 pl-0 xl:block">
          <div className="panel sticky top-3 max-h-[calc(100vh-1.5rem)] overflow-y-auto rounded-3xl p-4">
            <LiveOps />
          </div>
        </aside>
      </div>

      {/* ...and in a drawer on smaller ones. */}
      {opsOpen && (
        <div className="fixed inset-0 z-40 xl:hidden" role="dialog" aria-modal="true" aria-label="Live Ops" id="live-ops-drawer">
          <button type="button" aria-label="Close Live Ops" onClick={() => setOpsOpen(false)} className="absolute inset-0 bg-slate-900/25 backdrop-blur-sm" />
          <div className="slide-in absolute inset-y-2 right-2 w-[min(360px,calc(100vw-1rem))] overflow-y-auto rounded-3xl bg-white p-4 shadow-2xl">
            <div className="mb-3 flex justify-end">
              <button type="button" onClick={() => setOpsOpen(false)} className="rounded-xl px-2.5 py-1 text-sm font-semibold text-slate-600 hover:bg-slate-100">
                Close
              </button>
            </div>
            <LiveOps compact />
          </div>
        </div>
      )}
      <ChatWidget />
    </div>
  );
}

"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useState } from "react";
import { Menu, X } from "lucide-react";
import { LogoMark, NavIcon, type NavIconName } from "@/components/layout/nav-icons";
import { SignOutButton } from "@/features/auth/sign-out-button";
import { useSession } from "@/features/auth/use-session";
import { useActionWatcher } from "@/features/dashboard/action-watcher";
import { ChatWidget } from "@/features/dashboard/chat-view";
import { usePendingApprovals } from "@/features/dashboard/hooks";
import { DemoBanner } from "@/features/dashboard/demo-banner";
import { LiveOps, LiveTicker } from "@/features/dashboard/live-ops";
import { useRealtimeSync } from "@/features/dashboard/use-realtime-sync";
import { useMediaQuery } from "@/lib/use-media-query";
import { useOnboarding } from "@/features/onboarding/use-onboarding";

/** Each page has its own tile colour (two gradient stops, the darker side, the glow), so it is found by colour AND by name. */
type Tile = { t1: string; t2: string; ts: string; tg: string };
const tile = (t1: string, t2: string, ts: string, tg: string): Tile => ({ t1, t2, ts, tg });
const NAV: { href: string; label: string; icon: NavIconName; tile: Tile }[] = [
  { href: "/", label: "Sites", icon: "sites", tile: tile("#818cf8", "#4f46e5", "#3730a3", "rgba(79,70,229,0.6)") },
  { href: "/incidents", label: "Incidents", icon: "incidents", tile: tile("#fb923c", "#dc2626", "#991b1b", "rgba(220,38,38,0.55)") },
  { href: "/approvals", label: "Approvals", icon: "approvals", tile: tile("#34d399", "#059669", "#065f46", "rgba(5,150,105,0.55)") },
  { href: "/runs", label: "Agent runs", icon: "runs", tile: tile("#c084fc", "#7c3aed", "#5b21b6", "rgba(124,58,237,0.55)") },
  { href: "/usage", label: "AI usage", icon: "usage", tile: tile("#fbbf24", "#d97706", "#92400e", "rgba(217,119,6,0.55)") },
  { href: "/audit", label: "Audit log", icon: "audit", tile: tile("#7dd3fc", "#0284c7", "#075985", "rgba(2,132,199,0.55)") },
  { href: "/whatsapp", label: "WhatsApp", icon: "whatsapp", tile: tile("#4ade80", "#25d366", "#128c7e", "rgba(37,211,102,0.55)") },
  { href: "/settings", label: "Settings", icon: "settings", tile: tile("#94a3b8", "#475569", "#1e293b", "rgba(71,85,105,0.55)") },
];

function isActive(pathname: string, href: string): boolean {
  if (href === "/") return pathname === "/" || pathname.startsWith("/sites");
  return pathname === href || pathname.startsWith(`${href}/`);
}

type Drawer = "nav" | "ops";

/**
 * The frame around every logged-in screen. It changes with the width of the screen, so nothing is squeezed:
 * - phones (below 768 px): a top bar with a menu button; the menu and Live Ops open as drawers;
 * - tablets (768 to 1023 px): a slim menu of icons on the left (the names show as tooltips and to screen readers);
 * - laptops (1024 px and up): the full menu with names;
 * - wide screens (1536 px and up): Live Ops stays open on the right; below that it is one click away in the top bar.
 * The menu fits a short laptop screen without its own scrollbar; if it ever does not, it scrolls on its own, quietly.
 */
export function AppShell({ children }: { children: React.ReactNode }) {
  useRealtimeSync();
  const wide = useMediaQuery("(min-width: 1536px)");
  useActionWatcher();
  const pathname = usePathname();
  // A drawer remembers the page it was opened on, so it closes again when the page changes; Escape closes it too (HCI: an easy way out).
  const [drawerOn, setDrawerOn] = useState<{ kind: Drawer; path: string } | null>(null);
  const drawer = drawerOn?.path === pathname ? drawerOn.kind : null;
  const open = (kind: Drawer) => setDrawerOn({ kind, path: pathname });
  const close = () => setDrawerOn(null);
  useEffect(() => {
    if (!drawer) return;
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && setDrawerOn(null);
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [drawer]);

  return (
    <div className="flex min-h-dvh flex-1">
      <aside className="z-30 hidden shrink-0 md:sticky md:top-0 md:block md:h-dvh md:w-[88px] md:p-3 md:pr-0 lg:w-[252px]">
        <div className="panel flex h-full flex-col rounded-3xl p-2.5 lg:p-3">
          <SideNav pathname={pathname} />
        </div>
      </aside>

      <div className="flex min-w-0 flex-1">
        <div className="flex min-w-0 flex-1 flex-col">
          {/* The top bar: the menu button on phones, what is working right now, and the way to Live Ops below wide screens. */}
          <div className="sticky top-0 z-20 px-3 pt-3 md:px-5">
            <div className="panel flex h-14 items-center gap-2 rounded-2xl px-2.5 sm:gap-3 sm:px-4">
              <button
                type="button"
                onClick={() => open("nav")}
                aria-label="Open the menu"
                aria-expanded={drawer === "nav"}
                aria-controls="nav-drawer"
                className="grid size-10 shrink-0 place-items-center rounded-xl text-slate-700 transition hover:bg-indigo-50 hover:text-indigo-700 md:hidden"
              >
                <Menu aria-hidden className="size-5" />
              </button>
              <Link href="/" className="shrink-0 md:hidden" aria-label="WatchDog home">
                <LogoMark size={34} />
              </Link>
              <div className="min-w-0 flex-1">
                <LiveTicker />
              </div>
              <button
                type="button"
                onClick={() => open("ops")}
                aria-expanded={drawer === "ops"}
                aria-controls="live-ops-drawer"
                className="inline-flex h-10 shrink-0 items-center gap-1.5 rounded-xl bg-indigo-50 px-3 text-[13px] font-bold text-indigo-700 ring-1 ring-indigo-200 transition hover:bg-indigo-100 2xl:hidden"
              >
                <NavIcon name="live" className="size-4" />
                <span className="hidden sm:inline">Live Ops</span>
              </button>
            </div>
          </div>

          <main className="mx-auto w-full max-w-[1440px] min-w-0 flex-1 px-3 pt-5 pb-28 sm:px-4 md:px-5 md:pt-6 lg:px-7">
            <DemoBanner />
            {children}
          </main>
        </div>

        {/* Live Ops: always beside the page on wide screens. Mounted ONLY there: hidden with CSS it still asked for data every few seconds. */}
        {wide && (
          <aside className="w-[344px] shrink-0">
            <div className="sticky top-0 h-dvh p-3 pl-0">
              <div className="panel scroll-soft h-full overflow-y-auto rounded-3xl p-4">
                <LiveOps />
              </div>
            </div>
          </aside>
        )}
      </div>

      {drawer && (
        <div
          className="fixed inset-0 z-40"
          role="dialog"
          aria-modal="true"
          aria-label={drawer === "nav" ? "Menu" : "Live Ops"}
          id={drawer === "nav" ? "nav-drawer" : "live-ops-drawer"}
        >
          <button type="button" aria-label="Close" tabIndex={-1} onClick={close} className="spot-fade absolute inset-0 bg-slate-900/30 backdrop-blur-sm" />
          <div
            className={`absolute inset-y-2 flex w-[min(360px,calc(100vw-1rem))] flex-col overflow-hidden rounded-3xl bg-white shadow-2xl ${
              drawer === "nav" ? "drawer-left left-2" : "slide-in right-2"
            }`}
          >
            <div className="flex items-center justify-end p-2">
              <button type="button" onClick={close} aria-label="Close" className="grid size-10 place-items-center rounded-xl text-slate-600 hover:bg-slate-100">
                <X aria-hidden className="size-5" />
              </button>
            </div>
            <div className="scroll-soft -mt-2 flex min-h-0 flex-1 flex-col overflow-y-auto px-3 pb-3">
              {drawer === "nav" ? <SideNav pathname={pathname} full /> : <LiveOps compact />}
            </div>
          </div>
        </div>
      )}
      <ChatWidget />
    </div>
  );
}

/**
 * The menu: logo, pages and the person who is logged in. Between 768 and 1023 px it shows icons only (unless `full`, for the drawer).
 * Each item is at least 40 px high (a comfortable target, WCAG 2.5.8) and the page you are on is marked by colour, a bar AND aria-current.
 */
function SideNav({ pathname, full = false }: { pathname: string; full?: boolean }) {
  const { session } = useSession();
  const { tenant, profile } = useOnboarding();
  const pending = usePendingApprovals();
  // Hidden on tablets (icons only) unless this is the full menu of the drawer.
  const label = full ? "" : "md:max-lg:sr-only";
  const initials = (profile?.fullName ?? session?.user.email ?? "?").split(/[\s@.]+/).filter(Boolean).slice(0, 2).map((w) => w[0]?.toUpperCase()).join("");

  return (
    <>
      <Link href="/" className={`group flex items-center gap-2.5 rounded-2xl p-1 ${full ? "" : "md:max-lg:justify-center"}`}>
        <span className="shrink-0 transition-transform duration-500 group-hover:scale-110 group-hover:rotate-[8deg]">
          <LogoMark size={40} />
        </span>
        <span className={`min-w-0 ${label}`}>
          <span className="block bg-gradient-to-r from-indigo-700 to-teal-600 bg-clip-text text-[17px] leading-tight font-extrabold tracking-tight text-transparent">WatchDog</span>
          <span className="block truncate text-xs text-dim">{tenant?.name ?? "your servers, watched"}</span>
        </span>
      </Link>

      <nav aria-label="Main" className="scroll-soft -mx-1 mt-4 min-h-0 flex-1 overflow-y-auto px-1">
        <p className={`mb-1.5 px-3 text-[11px] font-bold tracking-[0.12em] text-slate-500 uppercase ${full ? "" : "md:max-lg:hidden"}`}>Menu</p>
        <ul className="space-y-1">
          {NAV.map((item, index) => {
            const active = isActive(pathname, item.href);
            const badge = item.href === "/approvals" && pending > 0 ? pending : 0;
            return (
              <li key={item.href} className="rise" style={{ animationDelay: `${index * 40}ms` }}>
                <Link
                  href={item.href}
                  aria-current={active ? "page" : undefined}
                  title={item.label}
                  className={`group relative flex min-h-10 items-center gap-3 rounded-xl px-2.5 py-1.5 text-[14px] font-semibold transition duration-200 ${
                    full ? "" : "md:max-lg:justify-center md:max-lg:px-0"
                  } ${
                    active
                      ? "bg-white text-indigo-800 shadow-[0_10px_22px_-12px_rgba(79,70,229,0.7)] ring-1 ring-indigo-200 before:absolute before:inset-y-2 before:-left-1 before:w-1.5 before:rounded-full before:bg-gradient-to-b before:from-indigo-500 before:to-teal-500"
                      : "text-slate-700 hover:bg-white/80 hover:text-indigo-700"
                  }`}
                >
                  <span
                    className={`tile3d grid size-9 shrink-0 place-items-center rounded-xl ${active ? "tile3d-on" : ""}`}
                    style={{ "--t1": item.tile.t1, "--t2": item.tile.t2, "--ts": item.tile.ts, "--tg": item.tile.tg } as React.CSSProperties}
                  >
                    <NavIcon name={item.icon} className="relative z-10 size-[18px]" />
                    {badge > 0 && (
                      <span className={`absolute -top-1.5 -right-1.5 z-20 grid min-w-[18px] place-items-center rounded-full bg-pink-600 px-1 text-[11px] leading-[18px] font-bold text-white ring-2 ring-white ${full ? "hidden" : "lg:hidden"}`}>
                        {badge}
                      </span>
                    )}
                  </span>
                  <span className={`min-w-0 flex-1 truncate ${label}`}>{item.label}</span>
                  {badge > 0 && (
                    <span
                      className={`pop-in grid min-w-6 place-items-center rounded-full px-1.5 text-[11px] leading-5 font-bold bg-pink-600 text-white ${full ? "" : "md:max-lg:hidden"}`}
                      aria-label={`${badge} waiting`}
                    >
                      {badge}
                    </span>
                  )}
                </Link>
              </li>
            );
          })}
        </ul>
      </nav>

      <div className={`mt-3 flex items-center gap-2.5 rounded-2xl bg-gradient-to-br from-indigo-50 to-teal-50 p-2 ring-1 ring-edge ${full ? "" : "md:max-lg:flex-col md:max-lg:p-1.5"}`}>
        <span
          className="grid size-9 shrink-0 place-items-center rounded-full bg-gradient-to-br from-indigo-500 to-teal-500 text-xs font-bold text-white shadow"
          title={profile?.fullName ?? session?.user.email ?? undefined}
        >
          {initials}
        </span>
        <div className={`min-w-0 flex-1 text-[13px] leading-snug ${label}`}>
          <p className="truncate font-semibold">{profile?.fullName}</p>
          <p className="truncate text-xs text-dim">{session?.user.email}</p>
        </div>
        <SignOutButton compact />
      </div>
    </>
  );
}

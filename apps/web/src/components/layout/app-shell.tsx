"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { LogoMark, NavIcon, type NavIconName } from "@/components/layout/nav-icons";
import { SignOutButton } from "@/features/auth/sign-out-button";
import { useSession } from "@/features/auth/use-session";
import { ChatWidget } from "@/features/dashboard/chat-view";
import { usePendingApprovals } from "@/features/dashboard/hooks";
import { DemoBanner } from "@/features/dashboard/demo-banner";
import { RoleProvider, RoleSwitch, ViewerBanner } from "@/features/dashboard/role";
import { useRealtimeSync } from "@/features/dashboard/use-realtime-sync";
import { useOnboarding } from "@/features/onboarding/use-onboarding";

const NAV: { href: string; label: string; icon: NavIconName }[] = [
  { href: "/", label: "Sites", icon: "sites" },
  { href: "/incidents", label: "Incidents", icon: "incidents" },
  { href: "/approvals", label: "Approvals", icon: "approvals" },
  { href: "/audit", label: "Audit log", icon: "audit" },
  { href: "/whatsapp", label: "WhatsApp", icon: "whatsapp" },
  { href: "/settings", label: "Settings", icon: "settings" },
];

function isActive(pathname: string, href: string): boolean {
  if (href === "/") return pathname === "/" || pathname.startsWith("/sites");
  return pathname === href || pathname.startsWith(`${href}/`);
}

/** The frame around every logged-in screen: a side menu on wide screens, a top menu on phones. */
export function AppShell({ children }: { children: React.ReactNode }) {
  return (
    <RoleProvider>
      <Frame>{children}</Frame>
    </RoleProvider>
  );
}

function Frame({ children }: { children: React.ReactNode }) {
  useRealtimeSync();
  const pathname = usePathname();
  const { session } = useSession();
  const { tenant, profile } = useOnboarding();
  const pending = usePendingApprovals();

  return (
    <div className="flex min-h-screen flex-1 flex-col md:flex-row">
      {/* The menu stays in place while the page scrolls. The bottom padding on wide screens leaves
          room for the chat button, which floats over the bottom left corner. */}
      <aside className="sticky top-0 z-30 flex shrink-0 flex-col gap-2 border-b border-edge bg-[rgba(6,10,18,0.92)] p-4 backdrop-blur-xl md:h-screen md:w-[220px] md:overflow-y-auto md:border-r md:border-b-0 md:px-4 md:py-6 md:pb-20">
        <div className="px-3 pb-3 md:pb-7">
          <Link href="/" className="flex items-center gap-2.5 text-lg font-bold tracking-tight">
            <LogoMark />
            WatchDog
          </Link>
          <p className="mt-1 truncate pl-[38px] text-xs text-dim">{tenant?.name}</p>
        </div>

        <nav aria-label="Main" className="flex gap-1 overflow-x-auto md:flex-col">
          {NAV.map((item) => {
            const active = isActive(pathname, item.href);
            return (
              <Link
                key={item.href}
                href={item.href}
                aria-current={active ? "page" : undefined}
                className={`flex items-center gap-3 rounded-[10px] px-3.5 py-2.5 text-sm font-medium whitespace-nowrap transition ${
                  active
                    ? "bg-gradient-to-r from-cyan/15 to-transparent text-cyan shadow-[inset_3px_0_0_var(--cyan)]"
                    : "text-dim hover:bg-cyan/5 hover:text-foreground"
                }`}
              >
                <NavIcon name={item.icon} />
                <span className="flex-1">{item.label}</span>
                {item.href === "/approvals" && pending > 0 && (
                  <span className="rounded-full bg-neon-red px-1.5 text-xs font-semibold text-background shadow-[0_0_10px_rgba(255,59,92,0.6)]">{pending}</span>
                )}
              </Link>
            );
          })}
        </nav>

        <div className="mt-auto hidden space-y-3 border-t border-edge px-3 pt-4 md:block">
          <RoleSwitch />
          <div className="text-[13px] leading-snug">
            <p className="truncate font-semibold uppercase">{profile?.fullName}</p>
            <p className="truncate text-xs text-dim">{session?.user.email}</p>
          </div>
          <SignOutButton />
        </div>
      </aside>

      <main className="mx-auto min-w-0 w-full max-w-[1400px] flex-1 p-4 md:px-8 md:pt-6 md:pb-10">
        <DemoBanner />
        <ViewerBanner />
        {children}
      </main>
      <ChatWidget />
    </div>
  );
}

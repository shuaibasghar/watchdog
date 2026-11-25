"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { SignOutButton } from "@/features/auth/sign-out-button";
import { useSession } from "@/features/auth/use-session";
import { ChatWidget } from "@/features/dashboard/chat-view";
import { usePendingApprovals } from "@/features/dashboard/hooks";
import { DemoBanner } from "@/features/dashboard/demo-banner";
import { RoleProvider, RoleSwitch, ViewerBanner } from "@/features/dashboard/role";
import { useRealtimeSync } from "@/features/dashboard/use-realtime-sync";
import { useOnboarding } from "@/features/onboarding/use-onboarding";

const NAV = [
  { href: "/", label: "Sites" },
  { href: "/incidents", label: "Incidents" },
  { href: "/approvals", label: "Approvals" },
  { href: "/audit", label: "Audit log" },
  { href: "/whatsapp", label: "WhatsApp" },
  { href: "/settings", label: "Settings" },
] as const;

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
      <aside className="sticky top-0 z-30 flex shrink-0 flex-col gap-4 border-b border-foreground/15 bg-background p-4 md:h-screen md:w-60 md:overflow-y-auto md:border-r md:border-b-0 md:pb-20">
        <div>
          <Link href="/" className="text-lg font-semibold">
            WatchDog
          </Link>
          <p className="truncate text-xs opacity-60">{tenant?.name}</p>
        </div>

        <nav aria-label="Main" className="flex gap-1 overflow-x-auto md:flex-col">
          {NAV.map((item) => {
            const active = isActive(pathname, item.href);
            return (
              <Link
                key={item.href}
                href={item.href}
                aria-current={active ? "page" : undefined}
                className={`flex items-center justify-between gap-2 rounded-lg px-3 py-2 text-sm whitespace-nowrap ${
                  active ? "bg-foreground text-background" : "hover:bg-foreground/10"
                }`}
              >
                {item.label}
                {item.href === "/approvals" && pending > 0 && (
                  <span className="rounded-full bg-red-600 px-1.5 text-xs font-medium text-white">{pending}</span>
                )}
              </Link>
            );
          })}
        </nav>

        <div className="mt-auto hidden space-y-3 md:block">
          <RoleSwitch />
          <div className="text-xs">
            <p className="truncate font-medium">{profile?.fullName}</p>
            <p className="truncate opacity-60">{session?.user.email}</p>
          </div>
          <SignOutButton />
        </div>
      </aside>

      <main className="min-w-0 flex-1 p-4 md:p-8">
        <DemoBanner />
        <ViewerBanner />
        {children}
      </main>
      <ChatWidget />
    </div>
  );
}

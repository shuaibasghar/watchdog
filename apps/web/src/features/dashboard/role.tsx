"use client";

import { isLive } from "@/lib/data-source";
import { createContext, useContext, useMemo, useState, type ReactNode } from "react";

export type Role = "owner" | "viewer";

type RoleApi = {
  role: Role;
  setRole: (role: Role) => void;
  /** Owners can change things (approve, add sites, edit settings). Viewers can only look. */
  isOwner: boolean;
};

const RoleContext = createContext<RoleApi | null>(null);
const STORAGE_KEY = "watchdog-demo-role";

function readStoredRole(): Role {
  // The real dashboard has only owners (they are the ones with a login): there is nothing to switch.
  if (isLive) return "owner";
  try {
    return sessionStorage.getItem(STORAGE_KEY) === "viewer" ? "viewer" : "owner";
  } catch {
    // Storage can be blocked (private window); the demo simply starts as owner.
    return "owner";
  }
}

/**
 * The role the dashboard is shown for.
 *
 * TODO(real API): the role comes from `tenant_members` and cannot be changed by the user; the
 * API refuses writes from viewers as well. Today this is a demo switch so both views can be seen.
 */
export function RoleProvider({ children }: { children: ReactNode }) {
  const [role, setRoleState] = useState<Role>(readStoredRole);

  const api = useMemo<RoleApi>(
    () => ({
      role,
      isOwner: role === "owner",
      setRole: (next) => {
        if (isLive) return;
        setRoleState(next);
        try {
          sessionStorage.setItem(STORAGE_KEY, next);
        } catch {
          // Not saved; the choice lasts until the page is reloaded.
        }
      },
    }),
    [role],
  );

  return <RoleContext.Provider value={api}>{children}</RoleContext.Provider>;
}

export function useRole(): RoleApi {
  const api = useContext(RoleContext);
  if (!api) throw new Error("useRole must be used inside <RoleProvider>");
  return api;
}

/** A small demo switch for the side menu: look at the dashboard as an owner or as a viewer. */
export function RoleSwitch() {
  const { role, setRole } = useRole();
  if (isLive) return null;
  return (
    <div className="space-y-1">
      <p className="text-[11px] font-semibold uppercase tracking-wide text-cyan/80">Demo: view as</p>
      <div role="group" aria-label="View as" className="flex rounded-lg border border-edge p-0.5">
        {(["owner", "viewer"] as const).map((r) => (
          <button
            key={r}
            type="button"
            aria-pressed={role === r}
            onClick={() => setRole(r)}
            className={`flex-1 rounded-md px-2 py-1 text-xs font-medium ${
              role === r ? "bg-cyan/15 text-cyan shadow-[inset_0_0_0_1px_rgba(0,240,255,0.35)]" : "text-dim hover:bg-cyan/5"
            }`}
          >
            {r === "owner" ? "Owner" : "Viewer"}
          </button>
        ))}
      </div>
    </div>
  );
}

/** Shown at the top of every screen when viewing as a viewer. */
export function ViewerBanner() {
  const { isOwner } = useRole();
  if (isOwner) return null;
  return (
    <p role="status" className="mb-4 rounded-xl border border-foreground/25 bg-foreground/5 p-3 text-sm">
      You are a <strong>viewer</strong>: you get alerts and can look at everything, but only owners can approve actions,
      add sites or change settings.
    </p>
  );
}

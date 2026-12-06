"use client";

import { useQueryClient } from "@tanstack/react-query";
import { LogOut } from "lucide-react";
import { useRouter } from "next/navigation";
import { getSupabase } from "@/lib/supabase/client";

/** `compact`: only the icon (with a label for screen readers and a tooltip). */
export function SignOutButton({ compact = false }: { compact?: boolean }) {
  const router = useRouter();
  const queryClient = useQueryClient();

  async function signOut() {
    await getSupabase().auth.signOut();
    // Drop cached data so the next person to log in on this browser never sees it.
    queryClient.clear();
    router.replace("/login");
  }

  if (compact) {
    return (
      <button
        type="button"
        onClick={signOut}
        aria-label="Log out"
        title="Log out"
        className="grid size-9 shrink-0 place-items-center rounded-xl text-slate-500 transition hover:bg-red-50 hover:text-red-600"
      >
        <LogOut aria-hidden className="size-[18px]" />
      </button>
    );
  }
  return (
    <button
      type="button"
      onClick={signOut}
      className="inline-flex w-full items-center justify-center gap-2 rounded-xl border border-edge bg-white px-3 py-2 text-[13px] font-semibold text-slate-600 transition hover:border-red-300 hover:bg-red-50 hover:text-red-600"
    >
      <LogOut aria-hidden className="size-4" />
      Log out
    </button>
  );
}

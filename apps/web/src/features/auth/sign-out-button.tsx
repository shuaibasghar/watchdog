"use client";

import { useQueryClient } from "@tanstack/react-query";
import { useRouter } from "next/navigation";
import { getSupabase } from "@/lib/supabase/client";

export function SignOutButton() {
  const router = useRouter();
  const queryClient = useQueryClient();

  async function signOut() {
    await getSupabase().auth.signOut();
    // Drop cached data so the next person to log in on this browser never sees it.
    queryClient.clear();
    router.replace("/login");
  }

  return (
    <button
      type="button"
      onClick={signOut}
      className="rounded-lg border border-foreground/25 px-3 py-1.5 text-sm hover:bg-foreground/10"
    >
      Log out
    </button>
  );
}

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
      className="w-full rounded-lg border border-edge bg-transparent px-3 py-2 text-[13px] text-dim transition hover:border-neon-red hover:text-neon-red"
    >
      Log out
    </button>
  );
}

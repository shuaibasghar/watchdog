"use client";

import { useQuery } from "@tanstack/react-query";
import { useSession } from "@/features/auth/use-session";
import { getSupabase } from "@/lib/supabase/client";
import type { Profile } from "@/types/profile";

export const profileQueryKey = (userId: string | undefined) => ["profile", userId] as const;

/** The logged-in user's profile, or null before onboarding. Row level security returns only their own row. */
export function useProfile() {
  const { session } = useSession();
  const userId = session?.user.id;

  return useQuery({
    queryKey: profileQueryKey(userId),
    enabled: Boolean(userId),
    queryFn: async (): Promise<Profile | null> => {
      const { data, error } = await getSupabase()
        .from("profiles")
        .select("full_name, phone, phone_verified_at")
        .limit(1)
        .maybeSingle();
      if (error) throw error;
      if (!data) return null;
      return {
        fullName: data.full_name,
        phone: data.phone,
        phoneVerified: data.phone_verified_at !== null,
      };
    },
  });
}

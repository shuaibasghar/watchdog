"use client";

import { useQuery } from "@tanstack/react-query";
import { useSession } from "@/features/auth/use-session";
import { getSupabase } from "@/lib/supabase/client";
import type { Tenant } from "@/types/tenant";

export const tenantQueryKey = (userId: string | undefined) => ["tenant", userId] as const;

/**
 * The logged-in user's tenant (organization), or null before onboarding.
 *
 * Read straight from Supabase: row level security only returns the user's own membership and
 * the tenants they belong to, so no filter is needed here.
 */
export function useTenant() {
  const { session } = useSession();
  const userId = session?.user.id;

  return useQuery({
    queryKey: tenantQueryKey(userId),
    enabled: Boolean(userId),
    queryFn: async (): Promise<Tenant | null> => {
      const { data, error } = await getSupabase()
        .from("tenant_members")
        .select("tenants(id, name)")
        .limit(1)
        .maybeSingle();
      if (error) throw error;
      if (!data) return null;

      // The embedded row comes back as an object (or a one-item list, depending on the types).
      const embedded = (data as { tenants: Tenant | Tenant[] | null }).tenants;
      const tenant = Array.isArray(embedded) ? embedded[0] : embedded;
      return tenant ?? null;
    },
  });
}

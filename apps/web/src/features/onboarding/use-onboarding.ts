"use client";

import { useProfile } from "./use-profile";
import { useTenant } from "./use-tenant";

/** Whether the user has finished onboarding: an organization and a profile. */
export function useOnboarding() {
  const tenant = useTenant();
  const profile = useProfile();

  return {
    tenant: tenant.data ?? null,
    profile: profile.data ?? null,
    isPending: tenant.isPending || profile.isPending,
    isError: tenant.isError || profile.isError,
    isComplete: Boolean(tenant.data) && Boolean(profile.data),
    refetch: () => Promise.all([tenant.refetch(), profile.refetch()]),
  };
}

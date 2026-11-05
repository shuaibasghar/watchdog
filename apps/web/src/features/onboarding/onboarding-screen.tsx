"use client";

import { useRouter } from "next/navigation";
import { useEffect } from "react";
import { OnboardingForm } from "./onboarding-form";
import { useOnboarding } from "./use-onboarding";

/** The onboarding page body. Someone who is already set up goes straight to the dashboard. */
export function OnboardingScreen() {
  const router = useRouter();
  const { tenant, isPending, isComplete } = useOnboarding();

  useEffect(() => {
    if (isComplete) router.replace("/");
  }, [isComplete, router]);

  // If loading failed the form is still shown: submitting answers 409 when onboarding is
  // already done, and the form treats that as success.
  if (isPending || isComplete) return null;

  return (
    <main className="flex flex-1 items-center justify-center p-6">
      {/* A user who already has an organization (for example one created by the admin script)
          is only asked for the personal details. */}
      <OnboardingForm needsOrganization={!tenant} />
    </main>
  );
}

"use client";

import { useOnboarding } from "@/features/onboarding/use-onboarding";
import { SignOutButton } from "./sign-out-button";
import { useSession } from "./use-session";

/** Placeholder home screen for a logged-in user. Replaced by the real dashboard later. */
export function SignedInHome() {
  const { session } = useSession();
  const { tenant, profile } = useOnboarding();

  return (
    <main className="flex flex-1 flex-col items-center justify-center gap-4 p-8">
      <h1 className="text-3xl font-semibold">WatchDog</h1>
      <div className="space-y-1 text-center text-sm opacity-80">
        <p>
          {profile?.fullName} &middot; {tenant?.name}
        </p>
        <p>{session?.user.email}</p>
        <p>
          WhatsApp {profile?.phone}
          {profile && !profile.phoneVerified && " (not verified yet)"}
        </p>
      </div>
      <SignOutButton />
    </main>
  );
}

"use client";

import { useRouter } from "next/navigation";
import { useEffect } from "react";
import { ScreenLoading } from "@/components/ui/query-state";
import { useOnboarding } from "./use-onboarding";

/** Shows its children only once onboarding is complete; otherwise sends the user to /onboarding. */
export function OnboardingGate({ children }: { children: React.ReactNode }) {
  const router = useRouter();
  const { isPending, isError, isComplete, refetch } = useOnboarding();

  useEffect(() => {
    if (!isPending && !isError && !isComplete) router.replace("/onboarding");
  }, [isPending, isError, isComplete, router]);

  if (isPending) return <ScreenLoading />;

  if (isError) {
    return (
      <main className="flex flex-1 flex-col items-center justify-center gap-3 p-8">
        <p role="alert" className="text-sm text-red-600 dark:text-red-400">
          Could not load your account.
        </p>
        <button
          type="button"
          onClick={() => refetch()}
          className="rounded-lg border border-foreground/25 px-3 py-1.5 text-sm hover:bg-foreground/10"
        >
          Try again
        </button>
      </main>
    );
  }

  if (!isComplete) return <ScreenLoading label="Opening setup..." />;
  return <>{children}</>;
}

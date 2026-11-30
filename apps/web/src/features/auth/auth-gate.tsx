"use client";

import { useRouter } from "next/navigation";
import { useEffect } from "react";
import { ScreenLoading } from "@/components/ui/query-state";
import { useSession } from "./use-session";

/** Shows its children only to a logged-in user; everyone else is sent to the login page. */
export function AuthGate({ children }: { children: React.ReactNode }) {
  const router = useRouter();
  const { session, loading } = useSession();

  useEffect(() => {
    if (!loading && !session) router.replace("/login");
  }, [loading, session, router]);

  if (loading || !session) return <ScreenLoading />;
  return <>{children}</>;
}

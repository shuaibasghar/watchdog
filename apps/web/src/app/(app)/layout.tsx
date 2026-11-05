import { AppShell } from "@/components/layout/app-shell";
import { AuthGate } from "@/features/auth/auth-gate";
import { OnboardingGate } from "@/features/onboarding/onboarding-gate";

/** Every screen in this group needs a login and finished onboarding, and gets the menu around it. */
export default function AppLayout({ children }: LayoutProps<"/">) {
  return (
    <AuthGate>
      <OnboardingGate>
        <AppShell>{children}</AppShell>
      </OnboardingGate>
    </AuthGate>
  );
}

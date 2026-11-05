import { AuthGate } from "@/features/auth/auth-gate";
import { OnboardingScreen } from "@/features/onboarding/onboarding-screen";

export default function OnboardingPage() {
  return (
    <AuthGate>
      <OnboardingScreen />
    </AuthGate>
  );
}

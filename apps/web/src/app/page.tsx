import { AuthGate } from "@/features/auth/auth-gate";
import { SignedInHome } from "@/features/auth/signed-in-home";
import { OnboardingGate } from "@/features/onboarding/onboarding-gate";

export default function Home() {
  return (
    <AuthGate>
      <OnboardingGate>
        <SignedInHome />
      </OnboardingGate>
    </AuthGate>
  );
}

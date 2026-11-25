"use client";

import { useMutation } from "@tanstack/react-query";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState, type FormEvent } from "react";
import { getSupabase } from "@/lib/supabase/client";
import { signupOutcome, validateSignup } from "./signup-rules";
import { useSession } from "./use-session";

const inputClass = "w-full rounded-lg border border-foreground/25 bg-transparent px-3 py-2 outline-none focus:border-foreground";

/** Create an account. The organization and the WhatsApp number come next, in the onboarding step after the first login. */
export function SignupForm() {
  const router = useRouter();
  const { session, loading } = useSession();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const [problem, setProblem] = useState<string | null>(null);

  useEffect(() => {
    if (session) router.replace("/");
  }, [session, router]);

  const signup = useMutation({
    mutationFn: async () => {
      const { data, error } = await getSupabase().auth.signUp({ email: email.trim(), password });
      if (error) throw error;
      return signupOutcome(Boolean(data.session));
    },
    onSuccess: (outcome) => {
      if (outcome.kind === "in") router.replace("/");
    },
  });

  function onSubmit(event: FormEvent) {
    event.preventDefault();
    if (signup.isPending) return;
    const found = validateSignup(email, password, confirm);
    setProblem(found);
    if (!found) signup.mutate();
  }

  if (loading || session) return null;

  if (signup.isSuccess && signup.data.kind === "check_email") {
    return (
      <div className="w-full max-w-sm space-y-4 rounded-2xl border border-foreground/15 p-8" role="status">
        <h1 className="text-2xl font-semibold">Almost there</h1>
        <p className="text-sm">{signup.data.message}</p>
        <Link href="/login" className="inline-block rounded-lg border border-foreground/30 px-4 py-2 text-sm font-medium hover:bg-foreground/5">
          Go to log in
        </Link>
      </div>
    );
  }

  return (
    <form onSubmit={onSubmit} className="w-full max-w-sm space-y-5 rounded-2xl border border-foreground/15 p-8">
      <div className="space-y-1">
        <h1 className="text-2xl font-semibold">Create your WatchDog account</h1>
        <p className="text-sm opacity-70">Then you add your site and your WhatsApp number.</p>
      </div>

      <div className="space-y-1.5">
        <label htmlFor="email" className="text-sm font-medium">
          Email
        </label>
        <input id="email" type="email" autoComplete="email" required value={email} onChange={(e) => setEmail(e.target.value)} className={inputClass} />
      </div>

      <div className="space-y-1.5">
        <label htmlFor="password" className="text-sm font-medium">
          Password
        </label>
        <input id="password" type="password" autoComplete="new-password" required minLength={8} maxLength={72} value={password} onChange={(e) => setPassword(e.target.value)} className={inputClass} />
        <p className="text-xs opacity-60">At least 8 characters.</p>
      </div>

      <div className="space-y-1.5">
        <label htmlFor="confirm" className="text-sm font-medium">
          Password again
        </label>
        <input id="confirm" type="password" autoComplete="new-password" required value={confirm} onChange={(e) => setConfirm(e.target.value)} className={inputClass} />
      </div>

      {(problem || signup.isError) && (
        <p role="alert" className="text-sm text-red-600 dark:text-red-400">
          {/* A server error says nothing about whether an address is already used. */}
          {problem ?? "The account could not be created. Check the details and try again."}
        </p>
      )}

      <button type="submit" disabled={signup.isPending} className="w-full rounded-[10px] border border-cyan/40 bg-gradient-to-br from-cyan/20 to-cyan/10 px-4 py-2.5 font-semibold text-cyan shadow-[0_0_20px_rgba(0,240,255,0.15)] transition hover:bg-cyan/25 disabled:opacity-60">
        {signup.isPending ? "Creating..." : "Create account"}
      </button>

      <p className="text-center text-sm">
        Already have an account?{" "}
        <Link href="/login" className="underline">
          Log in
        </Link>
      </p>
    </form>
  );
}

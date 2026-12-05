"use client";

import { WatchDogLoader } from "@/components/ui/loader";
import { useMutation } from "@tanstack/react-query";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState, type FormEvent } from "react";
import { ApiError, apiFetch } from "@/lib/api-client";
import { getSupabase } from "@/lib/supabase/client";
import { validateSignup } from "./signup-rules";
import { useSession } from "./use-session";

const inputClass = "w-full rounded-lg border border-slate-400 bg-white shadow-sm transition px-3 py-2 outline-none focus:border-indigo-500 focus:ring-4 focus:ring-indigo-100";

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
    // The account is made by the WatchDog API already confirmed (no email to wait for), and the person is logged in right away.
    mutationFn: async () => {
      await apiFetch("/auth/signup", { method: "POST", body: { email: email.trim(), password } });
      const { error } = await getSupabase().auth.signInWithPassword({ email: email.trim(), password });
      if (error) throw error;
    },
    onSuccess: () => router.replace("/"),
  });

  function onSubmit(event: FormEvent) {
    event.preventDefault();
    if (signup.isPending) return;
    const found = validateSignup(email, password, confirm);
    setProblem(found);
    if (!found) signup.mutate();
  }

  if (loading || session) return null;

  return (
    <form onSubmit={onSubmit} className="panel rise w-full max-w-sm space-y-5 rounded-3xl p-8">
      <div className="flex justify-center"><WatchDogLoader size={72} calm /></div>
      <div className="space-y-1">
        <h1 className="bg-gradient-to-r from-slate-900 via-indigo-800 to-teal-700 bg-clip-text text-center text-2xl font-extrabold text-transparent">Create your WatchDog account</h1>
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
          {problem ?? (signup.error instanceof ApiError ? signup.error.message : "The account could not be created. Check the details and try again.")}
        </p>
      )}

      <button type="submit" disabled={signup.isPending} className="w-full rounded-[10px] bg-gradient-to-b from-indigo-500 to-indigo-600 px-4 py-2.5 font-semibold text-white shadow-[0_6px_16px_-4px_rgba(79,70,229,0.55)] transition hover:-translate-y-0.5 disabled:opacity-60">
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

"use client";

import { useMutation } from "@tanstack/react-query";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState, type FormEvent } from "react";
import { getSupabase } from "@/lib/supabase/client";
import { useSession } from "./use-session";

export function LoginForm() {
  const router = useRouter();
  const { session, loading } = useSession();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");

  // Someone who is already logged in has no reason to see the login form.
  useEffect(() => {
    if (session) router.replace("/");
  }, [session, router]);

  const login = useMutation({
    mutationFn: async () => {
      const { error } = await getSupabase().auth.signInWithPassword({
        email: email.trim(),
        password,
      });
      if (error) throw error;
    },
    onSuccess: () => router.replace("/"),
  });

  function onSubmit(event: FormEvent) {
    event.preventDefault();
    if (!login.isPending) login.mutate();
  }

  if (loading || session) return null;

  return (
    <form onSubmit={onSubmit} className="w-full max-w-sm space-y-5 rounded-2xl border border-foreground/15 p-8">
      <div className="space-y-1">
        <h1 className="text-2xl font-semibold">Log in to WatchDog</h1>
        <p className="text-sm opacity-70">Use the email and password for your account.</p>
      </div>

      <div className="space-y-1.5">
        <label htmlFor="email" className="text-sm font-medium">
          Email
        </label>
        <input
          id="email"
          type="email"
          autoComplete="email"
          required
          value={email}
          onChange={(e) => setEmail(e.target.value)}
          className="w-full rounded-lg border border-foreground/25 bg-transparent px-3 py-2 outline-none focus:border-foreground"
        />
      </div>

      <div className="space-y-1.5">
        <label htmlFor="password" className="text-sm font-medium">
          Password
        </label>
        <input
          id="password"
          type="password"
          autoComplete="current-password"
          required
          value={password}
          onChange={(e) => setPassword(e.target.value)}
          className="w-full rounded-lg border border-foreground/25 bg-transparent px-3 py-2 outline-none focus:border-foreground"
        />
      </div>

      {login.isError && (
        <p role="alert" className="text-sm text-red-600 dark:text-red-400">
          {/* Same message for a wrong email and a wrong password, so it reveals nothing. */}
          Wrong email or password.
        </p>
      )}

      <button
        type="submit"
        disabled={login.isPending}
        className="w-full rounded-[10px] border border-cyan/40 bg-gradient-to-br from-cyan/20 to-cyan/10 px-4 py-2.5 font-semibold text-cyan shadow-[0_0_20px_rgba(0,240,255,0.15)] transition hover:bg-cyan/25 disabled:opacity-60"
      >
        {login.isPending ? "Logging in..." : "Log in"}
      </button>

      <p className="text-center text-sm">
        New here?{" "}
        <Link href="/signup" className="underline">
          Create an account
        </Link>
      </p>
    </form>
  );
}

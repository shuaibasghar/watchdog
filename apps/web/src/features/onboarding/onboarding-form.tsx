"use client";

import { WatchDogLoader } from "@/components/ui/loader";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useRouter } from "next/navigation";
import { useState, type FormEvent } from "react";
import { useToast } from "@/components/ui/toast";
import { useSession } from "@/features/auth/use-session";
import { ApiError, apiFetch } from "@/lib/api-client";
import { profileQueryKey } from "./use-profile";
import { tenantQueryKey } from "./use-tenant";

const MAX_NAME_LENGTH = 80;
const inputClass =
  "w-full rounded-lg border border-slate-400 bg-white shadow-sm transition px-3 py-2 outline-none focus:border-indigo-500 focus:ring-4 focus:ring-indigo-100";

export function OnboardingForm({ needsOrganization }: { needsOrganization: boolean }) {
  const router = useRouter();
  const queryClient = useQueryClient();
  const { session } = useSession();
  const toast = useToast();
  const [fullName, setFullName] = useState("");
  const [phone, setPhone] = useState("");
  const [organization, setOrganization] = useState("");

  const submit = useMutation({
    mutationFn: () =>
      apiFetch("/onboarding", {
        method: "POST",
        body: {
          full_name: fullName,
          // Optional for now: an empty field means no number yet.
          phone: phone.trim() || undefined,
          // Left out when the user already has an organization.
          organization_name: needsOrganization ? organization : undefined,
        },
      }),
    onSettled: async (_data, error) => {
      // 409 means onboarding was already completed (a double click or a second tab), which is
      // the state we wanted anyway, so carry on to the dashboard.
      // Any other failure is shown in an error box (also setup mistakes like a missing API URL).
      if (error && !(error instanceof ApiError && error.status === 409)) {
        toast.error(error.message);
        return;
      }
      const userId = session?.user.id;
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: tenantQueryKey(userId) }),
        queryClient.invalidateQueries({ queryKey: profileQueryKey(userId) }),
      ]);
      toast.success("Your account is set up.");
      router.replace("/");
    },
  });

  const ready = fullName.trim() && (!needsOrganization || organization.trim());

  function onSubmit(event: FormEvent) {
    event.preventDefault();
    if (!submit.isPending && ready) submit.mutate();
  }

  return (
    <form onSubmit={onSubmit} className="panel rise w-full max-w-sm space-y-5 rounded-3xl p-8">
      <div className="flex justify-center"><WatchDogLoader size={72} calm /></div>
      <div className="space-y-1">
        <h1 className="bg-gradient-to-r from-slate-900 via-indigo-800 to-teal-700 bg-clip-text text-center text-2xl font-extrabold text-transparent">Set up your account</h1>
        <p className="text-sm opacity-70">One more step before you add your first website.</p>
      </div>

      <div className="space-y-1.5">
        <label htmlFor="full-name" className="text-sm font-medium">
          Your name
        </label>
        <input
          id="full-name"
          type="text"
          autoComplete="name"
          required
          maxLength={MAX_NAME_LENGTH}
          value={fullName}
          onChange={(e) => setFullName(e.target.value)}
          className={inputClass}
        />
      </div>

      <div className="space-y-1.5">
        <label htmlFor="phone" className="text-sm font-medium">
          WhatsApp number <span className="font-normal text-dim">(optional)</span>
        </label>
        <input
          id="phone"
          type="tel"
          autoComplete="tel"
          inputMode="tel"
          placeholder="+923001234567"
          value={phone}
          onChange={(e) => setPhone(e.target.value)}
          className={inputClass}
        />
        <p className="text-xs opacity-60">
          With the country code, for example +923001234567. You can add it later in Settings.
        </p>
      </div>

      {needsOrganization && (
        <div className="space-y-1.5">
          <label htmlFor="organization" className="text-sm font-medium">
            Organization name
          </label>
          <input
            id="organization"
            type="text"
            autoComplete="organization"
            required
            maxLength={MAX_NAME_LENGTH}
            placeholder="For example: Acme Traders"
            value={organization}
            onChange={(e) => setOrganization(e.target.value)}
            className={inputClass}
          />
          <p className="text-xs opacity-60">Your business or project name. Your websites are added under it.</p>
        </div>
      )}

      <button
        type="submit"
        disabled={submit.isPending || !ready}
        className="w-full rounded-[10px] bg-gradient-to-b from-indigo-500 to-indigo-600 px-4 py-2.5 font-semibold text-white shadow-[0_6px_16px_-4px_rgba(79,70,229,0.55)] transition hover:-translate-y-0.5 disabled:opacity-60"
      >
        {submit.isPending ? "Saving..." : "Continue"}
      </button>
    </form>
  );
}

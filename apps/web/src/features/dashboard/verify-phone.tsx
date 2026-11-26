"use client";

import { useState, type FormEvent } from "react";
import { buttonClass, outlineButtonClass } from "@/components/ui/card";
import { useToast } from "@/components/ui/toast";
import { isLive } from "@/lib/data-source";
import { useNow } from "@/lib/use-now";
import { useConfirmPhoneCode, useSendPhoneCode } from "./hooks";

const RESEND_SECONDS = 30;

/**
 * Confirm a WhatsApp number with a 6 digit code: ask for a code, type it, done.
 * Only a verified owner can approve actions on WhatsApp.
 *
 * TODO(real API): the code arrives on WhatsApp. Today the dummy backend returns it so the demo
 * works without WhatsApp, and it is shown here as a hint.
 */
export function VerifyPhone({ personId, label = "Verify number" }: { personId: string; label?: string }) {
  // Live: no code is sent. WhatsApp proves the number when the person writes VERIFY to the WatchDog number from it.
  return isLive ? (
    <p className="text-xs text-dim">
      From this number, send <strong>VERIFY</strong> to the WatchDog number on WhatsApp (see the WhatsApp page).
    </p>
  ) : (
    <VerifyByCode personId={personId} label={label} />
  );
}

function VerifyByCode({ personId, label }: { personId: string; label: string }) {
  const toast = useToast();
  const send = useSendPhoneCode();
  const confirm = useConfirmPhoneCode();
  const [sentAt, setSentAt] = useState<number | null>(null);
  const [demoCode, setDemoCode] = useState<string | null>(null);
  const [code, setCode] = useState("");
  const now = useNow(1000);

  const waitLeft = sentAt === null ? 0 : Math.max(0, RESEND_SECONDS - Math.floor((now - sentAt) / 1000));

  function ask() {
    send.mutate(personId, {
      onSuccess: (result) => {
        setSentAt(Date.now());
        // A new code means a fresh, empty box.
        setCode("");
        setDemoCode(result.demoCode ?? null);
        toast.success(`Code sent on WhatsApp. It works for ${result.expiresInMinutes} minutes.`);
      },
      onError: (error) => toast.error(error.message),
    });
  }

  function submit(event: FormEvent) {
    event.preventDefault();
    if (confirm.isPending || code.length !== 6) return;
    confirm.mutate(
      { personId, code },
      {
        onSuccess: () => toast.success("Number verified."),
        onError: (error) => toast.error(error.message),
      },
    );
  }

  if (sentAt === null) {
    return (
      <button type="button" onClick={ask} disabled={send.isPending} className={outlineButtonClass}>
        {send.isPending ? "Sending..." : label}
      </button>
    );
  }

  return (
    <form onSubmit={submit} className="space-y-2">
      <div className="flex flex-wrap items-center gap-2">
        <label htmlFor={`code-${personId}`} className="sr-only">
          6 digit code
        </label>
        <input
          id={`code-${personId}`}
          value={code}
          onChange={(e) => setCode(e.target.value.replace(/\D/g, "").slice(0, 6))}
          inputMode="numeric"
          autoComplete="one-time-code"
          placeholder="6 digit code"
          className="w-36 rounded-lg border border-foreground/25 bg-transparent px-3 py-2 text-center font-mono tracking-widest outline-none focus:border-foreground"
        />
        <button type="submit" disabled={confirm.isPending || code.length !== 6} className={buttonClass}>
          {confirm.isPending ? "Checking..." : "Confirm"}
        </button>
        <button type="button" onClick={ask} disabled={send.isPending || waitLeft > 0} className={outlineButtonClass}>
          {waitLeft > 0 ? `Send again in ${waitLeft}s` : "Send again"}
        </button>
      </div>
      {demoCode && <p className="text-xs opacity-60">Demo only: your code is {demoCode}. A real code arrives on WhatsApp.</p>}
    </form>
  );
}

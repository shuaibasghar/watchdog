"use client";

import Link from "next/link";
import { useEffect, useMemo, useRef, useState, type FormEvent, type ReactNode } from "react";
import { Card, PageHeader } from "@/components/ui/card";
import { LoadError, Loading } from "@/components/ui/query-state";
import { Badge } from "@/components/ui/status-badge";
import { useToast } from "@/components/ui/toast";
import { describeAction } from "@/lib/format";
import type { Command, Incident, Site } from "@/types/dashboard";
import { useAskAgent, useCommands, useDecideCommand, useIncidents, usePeople, useSettings, useSites } from "./hooks";
import { LiveNotice } from "./live-notice";
import { useRole } from "./role";

type Bubble = {
  id: string;
  at: number;
  from: "bot" | "user";
  text: string;
  /** Quick-reply buttons under a bot message, for a request that is still waiting. */
  command?: Command;
};

const time = (at: number) => new Date(at).toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" });

/** WhatsApp writes *bold*; show it the way the phone will. */
function rich(text: string): ReactNode[] {
  return text.split(/(\*[^*]+\*)/g).map((part, index) =>
    part.startsWith("*") && part.endsWith("*") && part.length > 2 ? <strong key={index}>{part.slice(1, -1)}</strong> : part,
  );
}

function alertText(incident: Incident, minutes: number): string {
  const d = incident.diagnosis;
  if (d === null) {
    return `⚠️ *${incident.siteName}*: ${incident.summary}\nThe agent has not looked at this yet.`;
  }
  if (incident.type === "suspected_attack") {
    return [
      `⚠️ *${incident.siteName}*: traffic is about 12 times normal (${minutes} min).`,
      `Most requests come from 3 addresses and hit /login. Likely cause: ${d.likelyCause}.`,
      `Confidence: ${d.confidence}.`,
      "",
      ...(incident.advice ?? []).slice(0, 3).map((a) => `• ${a}`),
      "",
      "I cannot block anything myself.",
    ].join("\n");
  }
  if (d.likelyCause === null) {
    return `🟡 *${incident.siteName}* is slow.\nI am *not sure* why. I checked ${d.evidenceCount} things and none points to one cause, so I am not proposing any action. Open the dashboard to see what I looked at.`;
  }
  const lead = incident.type === "site_down" ? `🔴 *${incident.siteName}* is down for ${minutes} min.` : `🟠 *${incident.siteName}*: ${incident.summary}`;
  return `${lead}\nLikely cause: ${d.likelyCause}.\nConfidence: ${d.confidence} (${d.evidenceCount} tool results).`;
}

/** Turn the live demo data into the messages an owner would have received. */
function buildConversation(sites: Site[], incidents: Incident[], commands: Command[]): Bubble[] {
  const bubbles: Bubble[] = [];
  const now = Date.now();

  for (const incident of incidents) {
    if (incident.status !== "open") continue;
    const at = Date.parse(incident.openedAt) + 30_000;
    bubbles.push({ id: `inc-${incident.id}`, at, from: "bot", text: alertText(incident, Math.max(1, Math.round((now - Date.parse(incident.openedAt)) / 60_000))) });
  }

  for (const c of commands) {
    const requested = Date.parse(c.requestedAt);
    const minutes = Math.max(1, Math.round((Date.parse(c.expiresAt) - requested) / 60_000));
    bubbles.push({
      id: `req-${c.id}`,
      at: requested,
      from: "bot",
      text: `*${describeAction(c.action, c.target)}* on ${c.siteName}?\nWhy: ${c.reason}\nThis request expires in ${minutes} min. Reply *APPROVE* or *REJECT*.`,
      command: c.status === "pending_approval" ? c : undefined,
    });

    const decided = c.decidedAt ? Date.parse(c.decidedAt) : 0;
    if (c.status === "expired") {
      bubbles.push({ id: `exp-${c.id}`, at: Date.parse(c.expiresAt), from: "bot", text: `⏱ The request to ${describeAction(c.action, c.target).toLowerCase()} expired because nobody answered. Nothing was run.` });
    } else if (decided) {
      const approved = ["approved", "running", "succeeded", "failed"].includes(c.status);
      if (c.decidedVia === "whatsapp") {
        bubbles.push({ id: `ans-${c.id}`, at: decided, from: "user", text: approved ? "APPROVE" : "REJECT" });
      } else {
        bubbles.push({ id: `dash-${c.id}`, at: decided, from: "bot", text: `ℹ️ ${approved ? "Approved" : "Rejected"} on the dashboard.` });
      }
      bubbles.push({
        id: `res-${c.id}`,
        at: decided + 2_000,
        from: "bot",
        text:
          c.status === "succeeded"
            ? `✅ *${describeAction(c.action, c.target)}* is done and checked. ${c.siteName} is answering again.`
            : c.status === "failed"
              ? `❌ *${describeAction(c.action, c.target)}* did not work. Please look at ${c.siteName}.`
              : approved
                ? `⏳ Approved. *${describeAction(c.action, c.target)}* is waiting for the collector or running now.`
                : "Okay, nothing was run.",
      });
    }
  }

  void sites;
  return bubbles.sort((a, b) => a.at - b.at);
}

function statusText(sites: Site[]): string {
  const label = { up: "up", down: "DOWN", degraded: "slow", unknown: "unknown (collector silent)", unverified: "not verified" } as const;
  return ["*Status*", ...sites.map((s) => `• ${s.name}: ${label[s.status]}`)].join("\n");
}

export function WhatsAppPreview() {
  const toast = useToast();
  const { isOwner } = useRole();
  const sites = useSites();
  const incidents = useIncidents();
  const commands = useCommands();
  const settings = useSettings();
  const people = usePeople();
  const decide = useDecideCommand();
  const ask = useAskAgent();

  const [typed, setTyped] = useState<Bubble[]>([]);
  const [text, setText] = useState("");
  const nextId = useRef(0);
  const bottom = useRef<HTMLDivElement>(null);

  const conversation = useMemo(
    () => buildConversation(sites.data ?? [], incidents.data ?? [], commands.data ?? []),
    [sites.data, incidents.data, commands.data],
  );
  const all = [...conversation, ...typed];
  const self = people.data?.find((p) => p.isSelf);

  useEffect(() => {
    bottom.current?.scrollIntoView({ block: "end" });
  }, [all.length, ask.isPending]);

  function say(from: Bubble["from"], message: string) {
    setTyped((current) => [...current, { id: `typed-${nextId.current++}`, at: Date.now(), from, text: message }]);
  }

  function send(question: string) {
    const clean = question.trim();
    if (!clean || ask.isPending) return;
    say("user", clean);
    setText("");
    const lower = clean.toLowerCase();
    if (lower === "status") {
      say("bot", statusText(sites.data ?? []));
    } else if (lower === "help") {
      say("bot", "You can send:\n• *STATUS*\n• *WHY* <site>\n• *APPROVE* or *REJECT* (owners only)\n• any question, like \"errors in the last hour\"");
    } else {
      ask.mutate({ question: lower.replace(/^why /, "why is ") }, { onSuccess: (reply) => say("bot", reply.answer), onError: (error) => toast.error(error.message) });
    }
  }

  function answer(command: Command, decision: "approve" | "reject") {
    decide.mutate(
      { id: command.id, decision, via: "whatsapp" },
      {
        onSuccess: () => toast.success(decision === "approve" ? "Approved via WhatsApp. The dashboard shows it too." : "Rejected via WhatsApp."),
        onError: (error) => toast.error(error.message),
      },
    );
  }

  function onSubmit(event: FormEvent) {
    event.preventDefault();
    send(text);
  }

  const loading = sites.isPending || incidents.isPending || commands.isPending;
  const failed = sites.isError || incidents.isError || commands.isError;

  return (
    <>
      <PageHeader
        title="WhatsApp"
        subtitle="A preview of what owners receive and can send. Messages are built from your live demo data."
        action={<Badge tone="amber">Preview: not connected yet</Badge>}
      />

      <LiveNotice>The phone below is a preview built from your real sites and incidents. The real WhatsApp connection is above.</LiveNotice>

      {self && !self.verified && (
        <p role="status" className="mb-4 rounded-xl border border-amber-500/40 bg-amber-500/5 p-3 text-sm">
          Your WhatsApp number is <strong>not verified</strong>, so approving here is refused (as it will be for real).{" "}
          <Link href="/settings" className="underline">
            Verify it in Settings
          </Link>
          .
        </p>
      )}

      <div className="grid gap-6 lg:grid-cols-[24rem_1fr]">
        {/* The phone keeps WhatsApp's own colours so it looks like the real app in light and dark mode. */}
        <section aria-label="WhatsApp conversation" className="flex h-[36rem] w-full max-w-sm flex-col overflow-hidden rounded-3xl border-4 border-foreground/80 bg-[#efeae2] text-black shadow-xl">
          <header className="flex items-center gap-3 bg-[#075e54] px-4 py-3 text-white">
            <span aria-hidden className="grid size-9 place-items-center rounded-full bg-white/20 text-sm font-semibold">
              W
            </span>
            <div>
              <p className="text-sm font-semibold">WatchDog</p>
              <p className="text-xs opacity-80">business account</p>
            </div>
          </header>

          <div className="flex-1 space-y-2 overflow-y-auto p-3">
            {loading && <Loading label="Loading messages..." />}
            {failed && <LoadError onRetry={() => void Promise.all([sites.refetch(), incidents.refetch(), commands.refetch()])} />}
            {!loading && !failed && all.length === 0 && <p className="py-10 text-center text-sm opacity-60">No messages yet.</p>}
            {settings.data?.quietHours.enabled && (
              <p className="mx-auto w-fit rounded-lg bg-[#fff3c4] px-3 py-1 text-center text-xs">
                Quiet hours {settings.data.quietHours.from} to {settings.data.quietHours.to}: warnings wait, outages are still sent
              </p>
            )}

            {all.map((bubble) => (
              <div key={bubble.id} className={`flex ${bubble.from === "user" ? "justify-end" : "justify-start"}`}>
                <div className={`max-w-[85%] rounded-lg px-3 py-2 text-sm shadow-sm ${bubble.from === "user" ? "bg-[#d9fdd3]" : "bg-white"}`}>
                  <p className="break-words whitespace-pre-wrap">{rich(bubble.text)}</p>
                  {bubble.command && (
                    <div className="mt-2 flex gap-2 border-t border-black/10 pt-2">
                      {isOwner ? (
                        <>
                          <button type="button" disabled={decide.isPending} onClick={() => answer(bubble.command!, "approve")} className="flex-1 rounded-md py-1 text-center text-sm font-medium text-[#027eb5] hover:bg-black/5 disabled:opacity-50">
                            Approve
                          </button>
                          <button type="button" disabled={decide.isPending} onClick={() => answer(bubble.command!, "reject")} className="flex-1 rounded-md py-1 text-center text-sm font-medium text-[#027eb5] hover:bg-black/5 disabled:opacity-50">
                            Reject
                          </button>
                        </>
                      ) : (
                        <p className="text-xs opacity-60">Viewers get this alert but cannot approve.</p>
                      )}
                    </div>
                  )}
                  <p className="mt-1 text-right text-[10px] opacity-50">{time(bubble.at)}</p>
                </div>
              </div>
            ))}
            {ask.isPending && <p className="text-xs opacity-60">WatchDog is typing...</p>}
            <div ref={bottom} />
          </div>

          <div className="flex flex-wrap gap-1.5 bg-[#f0f0f0] px-3 pt-2">
            {["status", "why Acme API is down", "attack?"].map((chip) => (
              <button key={chip} type="button" onClick={() => send(chip)} className="rounded-full border border-black/20 bg-white px-2.5 py-0.5 text-xs hover:bg-black/5">
                {chip}
              </button>
            ))}
          </div>
          <form onSubmit={onSubmit} className="flex gap-2 bg-[#f0f0f0] p-3">
            <label htmlFor="wa-message" className="sr-only">
              Message
            </label>
            <input
              id="wa-message"
              value={text}
              onChange={(e) => setText(e.target.value)}
              maxLength={500}
              placeholder="Type a message"
              autoComplete="off"
              className="min-w-0 flex-1 rounded-full border-0 bg-white px-4 py-2 text-sm text-black outline-none"
            />
            <button type="submit" disabled={ask.isPending || !text.trim()} className="rounded-full bg-[#075e54] px-4 text-sm font-medium text-white disabled:opacity-50">
              Send
            </button>
          </form>
        </section>

        <div className="space-y-4">
          <Card>
            <h2 className="mb-2 font-semibold">Who gets what</h2>
            <ul className="space-y-2 text-sm">
              {people.data?.map((person) => (
                <li key={person.id} className="flex flex-wrap items-center justify-between gap-2">
                  <span>
                    {person.name} <span className="text-xs opacity-60">{person.phone || "your number"}</span>
                  </span>
                  <span className="flex gap-1.5">
                    <Badge tone={person.role === "owner" ? "green" : "gray"}>{person.role === "owner" ? "Alerts and approvals" : "Alerts only"}</Badge>
                    <Badge tone={person.verified ? "green" : "amber"}>{person.verified ? "Verified" : "Not verified"}</Badge>
                  </span>
                </li>
              ))}
            </ul>
            <p className="mt-3 text-xs opacity-60">Only an owner with a verified number can approve on WhatsApp.</p>
          </Card>

          <Card>
            <h2 className="mb-2 font-semibold">What you can send</h2>
            <ul className="space-y-1 text-sm">
              <li>
                <code className="rounded bg-foreground/10 px-1">APPROVE</code> or <code className="rounded bg-foreground/10 px-1">REJECT</code>: answer the open request
              </li>
              <li>
                <code className="rounded bg-foreground/10 px-1">STATUS</code>: the state of every site
              </li>
              <li>
                <code className="rounded bg-foreground/10 px-1">WHY &lt;site&gt;</code>: the diagnosis for a site
              </li>
              <li>Any question, like &quot;errors in the last hour&quot;</li>
            </ul>
          </Card>

          <Card>
            <h2 className="mb-2 font-semibold">Safety rules</h2>
            <ul className="list-disc space-y-1 pl-5 text-sm">
              <li>A request expires after {settings.data?.approvalTimeoutMinutes ?? "..."} minutes. If nobody answers, nothing runs.</li>
              <li>Only actions on the allowed list can be requested, and each one needs an owner&apos;s answer.</li>
              <li>WatchDog never blocks addresses or changes your firewall.</li>
              <li>The same request is shown on the dashboard, and an answer in one place updates the other.</li>
            </ul>
          </Card>
        </div>
      </div>
    </>
  );
}

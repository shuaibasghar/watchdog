"use client";

import { Card } from "@/components/ui/card";
import { LoadError, Loading } from "@/components/ui/query-state";
import { Badge } from "@/components/ui/status-badge";
import { buttonClass } from "@/components/ui/card";
import { useToast } from "@/components/ui/toast";
import { isLive } from "@/lib/data-source";
import { timeAgo } from "@/lib/format";
import { useNow } from "@/lib/use-now";
import type { WhatsappPerson } from "@/types/dashboard";
import { useChatHistory, useCheckWhatsapp, useSendWhatsappTest, useWhatsappStatus } from "./hooks";

/** "closes in 3 hours" / "closes in 40 minutes" for the end of a 24 hour window. */
function closesIn(iso: string, now: number): string {
  const minutes = Math.max(1, Math.round((Date.parse(iso) - now) / 60_000));
  return minutes >= 90 ? `${Math.round(minutes / 60)} hours left` : `${minutes} minutes left`;
}

function WindowBadge({ person, now }: { person: WhatsappPerson; now: number }) {
  if (person.windowOpen && person.windowClosesAt) return <Badge tone="green">Window open · {closesIn(person.windowClosesAt, now)}</Badge>;
  return <Badge tone="amber">Window closed</Badge>;
}

/**
 * The real WhatsApp connection: is it set up, who can be messaged right now, and what was sent and received.
 *
 * WatchDog sends plain text, never a template. WhatsApp allows that only within 24 hours after the person last wrote to the
 * WatchDog number (the "window"), so a demo starts with the owner sending one message from their phone.
 */
export function WhatsAppLive() {
  const toast = useToast();
  const status = useWhatsappStatus();
  const test = useSendWhatsappTest();
  const history = useChatHistory();
  const check = useCheckWhatsapp();
  const now = useNow(30_000);

  if (status.isPending) return <Loading />;
  if (status.isError) return <LoadError message={status.error.message} onRetry={() => status.refetch()} />;
  const s = status.data;
  const me = s.people.find((p) => p.isSelf);
  const number = s.businessNumber;

  return (
    <section aria-label="WhatsApp connection" className="space-y-4">
      <div>
        <h1 className="text-xl font-semibold">WhatsApp</h1>
        <p className="text-sm text-dim">Talk to WatchDog in your own words, the same as in the chat here. Alerts come as plain messages, with no template.</p>
      </div>

      {!isLive && (
        <p role="note" className="rounded-xl border border-foreground/25 bg-foreground/5 p-3 text-sm">
          This is the demo: nothing here is connected to WhatsApp. Switch to live mode to see the real connection.
        </p>
      )}

      <Card>
        <h2 className="mb-3 font-semibold">Connection</h2>
        {s.lastProblem && (
          <p role="alert" className="mb-3 rounded-xl border border-neon-red/40 bg-neon-red/10 p-3 text-sm">
            The last message could not be sent: {s.lastProblem}
          </p>
        )}
        <ul className="grid gap-2 text-sm sm:grid-cols-2">
          <li className="flex flex-wrap items-center gap-2">
            Sending <Badge tone={s.canSend ? "green" : "red"}>{s.canSend ? "Ready" : "Not set up"}</Badge>
            {!s.canSend && <span className="text-xs text-dim">needs WHATSAPP_ACCESS_TOKEN and WHATSAPP_PHONE_NUMBER_ID</span>}
          </li>
          <li className="flex flex-wrap items-center gap-2">
            Receiving <Badge tone={s.canReceive ? "green" : "red"}>{s.canReceive ? "Ready" : "Not set up"}</Badge>
            {!s.canReceive && <span className="text-xs text-dim">needs WHATSAPP_APP_SECRET and WHATSAPP_VERIFY_TOKEN</span>}
          </li>
        </ul>
        <div className="mt-3 flex flex-wrap items-center gap-3">
          <button
            type="button"
            className={buttonClass}
            disabled={check.isPending}
            onClick={() =>
              check.mutate(undefined, {
                onSuccess: (r) => (r.ok ? toast.success("WhatsApp accepted the access token and the phone number id.") : toast.error(r.problem ?? "The check failed.")),
                onError: (error) => toast.error(error.message),
              })
            }
          >
            {check.isPending ? "Checking..." : "Check the connection"}
          </button>
          <span className="text-xs text-dim">Asks Meta whether the access token and phone number id are good. Nothing is sent.</span>
        </div>
        <p className="mt-3 text-xs text-dim">
          In Meta&apos;s dashboard, set the webhook to <code className="font-mono">/whatsapp/webhook</code> on this API (over HTTPS) with the same verify token, and subscribe to
          &quot;messages&quot;.
        </p>
      </Card>

      <Card>
        <h2 className="mb-3 font-semibold">Start (opens the 24 hour window)</h2>
        <ol className="list-decimal space-y-1.5 pl-5 text-sm">
          <li>
            From your phone, send any message (for example <em>hi</em>) to the WatchDog number{" "}
            {s.chatLink ? (
              <a href={s.chatLink} target="_blank" rel="noreferrer" className="font-medium text-cyan hover:underline">
                {number ?? "open WhatsApp"}
              </a>
            ) : (
              <span className="font-medium">{number ?? "(the number is not shown here: set WHATSAPP_BUSINESS_NUMBER)"}</span>
            )}
            .
          </li>
          <li>Now ask anything: <em>how is my site?</em>, <em>why is it slow?</em>, <em>what is CPU steal?</em>. Type <strong>pending</strong> to see requests, and press Approve or Reject.</li>
        </ol>
        <p className="mt-3 text-xs text-dim">
          WatchDog can send plain text only for 24 hours after your last message. When the window is closed an alert is kept here as &quot;not sent&quot; instead of being sent as a paid template.
        </p>
        <div className="mt-4 flex flex-wrap items-center gap-3">
          <button
            type="button"
            className={buttonClass}
            disabled={test.isPending || !s.canSend || !me?.windowOpen}
            onClick={() => test.mutate(undefined, { onSuccess: () => toast.success("Test message sent."), onError: (error) => toast.error(error.message) })}
          >
            {test.isPending ? "Sending..." : "Send me a test message"}
          </button>
          {me && !me.windowOpen && <span className="text-xs text-dim">Send a message to the WatchDog number first.</span>}
        </div>
      </Card>

      <Card>
        <h2 className="mb-3 font-semibold">Who can be messaged</h2>
        {s.people.length === 0 ? (
          <p className="text-sm text-dim">No numbers yet. Add yours when you set up the account, or add people in Settings.</p>
        ) : (
          <ul className="divide-y divide-foreground/10 text-sm">
            {s.people.map((p) => (
              <li key={`${p.kind}-${p.phone}`} className="flex flex-wrap items-center justify-between gap-2 py-2">
                <span>
                  <span className="font-medium">{p.name}</span> <span className="font-mono text-xs text-dim">{p.phone}</span>
                  <span className="ml-2 text-xs text-dim">{p.kind === "owner" ? "owner" : "alerts only"}</span>
                </span>
                <WindowBadge person={p} now={now} />
              </li>
            ))}
          </ul>
        )}
      </Card>

      <Card>
        <h2 className="mb-1 font-semibold">Chat history</h2>
        <p className="mb-3 text-xs text-dim">Everything is saved: your WhatsApp conversation with WatchDog and the questions you asked in the dashboard chat, with the answers.</p>
        {history.isPending ? (
          <Loading />
        ) : history.isError ? (
          <LoadError message={history.error.message} onRetry={() => history.refetch()} />
        ) : history.data.pages.every((page) => page.items.length === 0) ? (
          <p className="text-sm text-dim">Nothing yet.</p>
        ) : (
          <>
            <ul className="space-y-3 text-sm">
              {history.data.pages.flatMap((page) => page.items).map((m) => (
                <li key={m.id} className="flex gap-3">
                  <span aria-hidden className={`mt-1.5 size-2 shrink-0 rounded-full ${m.direction === "in" ? "bg-cyan" : "bg-neon-green"}`} />
                  <div className="min-w-0">
                    <p className="break-words whitespace-pre-line">{m.text ?? `[${m.kind}]`}</p>
                    <p className="text-xs text-dim">
                      <span className="mr-1 rounded border border-edge px-1">{m.source === "whatsapp" ? "WhatsApp" : "Dashboard chat"}</span>
                      {m.direction === "in" ? "you" : "WatchDog"}
                      {m.phone ? ` · ${m.phone}` : ""}
                      {m.site ? ` · ${m.site}` : ""} · {timeAgo(m.at, now)}
                      {m.kind === "alert" ? " · alert" : ""}
                      {m.status && m.direction === "out" && m.source === "whatsapp" ? ` · ${m.status}` : ""}
                    </p>
                  </div>
                </li>
              ))}
            </ul>
            {history.hasNextPage && (
              <button type="button" onClick={() => history.fetchNextPage()} disabled={history.isFetchingNextPage} className={`${buttonClass} mt-4`}>
                {history.isFetchingNextPage ? "Loading..." : "Show older"}
              </button>
            )}
          </>
        )}
      </Card>
    </section>
  );
}

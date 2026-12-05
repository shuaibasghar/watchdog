"use client";

import { buttonClass } from "@/components/ui/card";
import { LoadError, Loading } from "@/components/ui/query-state";
import { timeAgo } from "@/lib/format";
import { useNow } from "@/lib/use-now";
import { useChatHistory } from "./hooks";

/** The WhatsApp conversation with WatchDog, and nothing else: your messages on the right, WatchDog's on the left. */
export function WhatsAppLive() {
  const history = useChatHistory();
  const now = useNow(30_000);

  const messages = history.data ? history.data.pages.flatMap((page) => page.items).filter((m) => m.source === "whatsapp") : [];

  return (
    <section aria-label="WhatsApp conversation" className="space-y-4">
      <h1 className="text-xl font-semibold">WhatsApp</h1>
      {history.isPending ? (
        <Loading />
      ) : history.isError ? (
        <LoadError message={history.error.message} onRetry={() => history.refetch()} />
      ) : messages.length === 0 ? (
        <p className="text-sm text-dim">No messages yet.</p>
      ) : (
        <>
          <ul className="space-y-2 text-sm">
            {messages.map((m) => {
              const mine = m.direction === "in";
              return (
                <li key={m.id} className={`flex ${mine ? "justify-end" : "justify-start"}`}>
                  <div className={`max-w-[85%] rounded-2xl px-3 py-2 ${mine ? "bg-cyan/15" : "bg-foreground/5"}`}>
                    <p className="wrap-break-word whitespace-pre-line">{m.text ?? `[${m.kind}]`}</p>
                    <p className="mt-1 text-right text-[11px] text-dim">{timeAgo(m.at, now)}</p>
                  </div>
                </li>
              );
            })}
          </ul>
          {history.hasNextPage && (
            <button type="button" onClick={() => history.fetchNextPage()} disabled={history.isFetchingNextPage} className={buttonClass}>
              {history.isFetchingNextPage ? "Loading..." : "Show older"}
            </button>
          )}
        </>
      )}
    </section>
  );
}

"use client";

import { Fragment, useLayoutEffect, useMemo, useRef, type ReactNode } from "react";
import { Check, CheckCheck, CircleAlert, Clock3, Lock, Paperclip } from "lucide-react";
import { LogoMark } from "@/components/layout/nav-icons";
import { LoadError, Loading } from "@/components/ui/query-state";
import { WhatsAppIcon } from "@/components/ui/whatsapp-icon";
import type { HistoryItem } from "@/types/dashboard";
import { useChatHistory } from "./hooks";

/**
 * The WhatsApp conversation with WatchDog, drawn like WhatsApp itself so it reads at once: WatchDog's messages on the left in white,
 * yours on the right in green, a date chip for every day, the time in each bubble, ticks for what WhatsApp reported (sent, delivered,
 * read, failed), WhatsApp's own *bold*, _italic_, ~struck~ and `code`, the newest at the bottom. Replying happens on the phone, which
 * the bar at the bottom says (the dashboard does not send WhatsApp messages).
 */
export function WhatsAppLive() {
  const history = useChatHistory();
  const scroller = useRef<HTMLDivElement>(null);
  const before = useRef<{ height: number; top: number } | null>(null);

  // Oldest first, as in WhatsApp (the API gives the newest first).
  const messages = useMemo(
    () =>
      history.data
        ? history.data.pages
            .flatMap((page) => page.items)
            .filter((m) => m.source === "whatsapp")
            .sort((a, b) => Date.parse(a.at) - Date.parse(b.at))
        : [],
    [history.data],
  );
  const phone = messages.find((m) => m.direction === "in" && m.phone)?.phone ?? messages.find((m) => m.phone)?.phone ?? null;

  // First load: show the newest message. Loading older ones: keep the same message under the eye instead of jumping.
  useLayoutEffect(() => {
    const box = scroller.current;
    if (!box) return;
    if (before.current) {
      box.scrollTop = box.scrollHeight - before.current.height + before.current.top;
      before.current = null;
    } else {
      box.scrollTop = box.scrollHeight;
    }
  }, [messages.length]);

  function loadOlder() {
    const box = scroller.current;
    if (box) before.current = { height: box.scrollHeight, top: box.scrollTop };
    void history.fetchNextPage();
  }

  return (
    <section aria-label="WhatsApp conversation" className="mx-auto max-w-3xl">
      <h1 className="mb-3 flex items-center gap-2 text-xl font-extrabold tracking-tight sm:text-2xl">
        <WhatsAppIcon filled className="size-7" /> WhatsApp
      </h1>

      <div className="flex h-[calc(100dvh-11rem)] min-h-[420px] flex-col overflow-hidden rounded-2xl shadow-[0_18px_50px_-20px_rgba(15,23,42,0.45)] ring-1 ring-black/10 sm:rounded-3xl">
        {/* The header, like a chat on the phone. */}
        <header className="flex items-center gap-3 bg-[#008069] px-3 py-2.5 text-white sm:px-4">
          <span className="grid size-10 shrink-0 place-items-center rounded-full bg-white">
            <LogoMark size={34} />
          </span>
          <div className="min-w-0 flex-1">
            <p className="truncate text-[15px] font-semibold">WatchDog</p>
            <p className="truncate text-xs text-white/80">{phone ? `Chat with ${maskPhone(phone)}` : "Your server's assistant"}</p>
          </div>
          <WhatsAppIcon className="size-6 text-white/90" />
        </header>

        {/* The conversation on WhatsApp's wallpaper. */}
        <div
          ref={scroller}
          className="scroll-soft flex-1 overflow-y-auto bg-[#efeae2] px-2 py-3 sm:px-6"
          style={{ backgroundImage: "radial-gradient(rgba(0,0,0,0.045) 1px, transparent 1px)", backgroundSize: "18px 18px" }}
        >
          {history.isPending ? (
            <Loading />
          ) : history.isError ? (
            <LoadError message={history.error.message} onRetry={() => history.refetch()} />
          ) : messages.length === 0 ? (
            <p className="mx-auto mt-10 w-fit rounded-lg bg-white/90 px-4 py-2 text-center text-sm text-slate-600 shadow-sm">
              No messages yet. Send &quot;status&quot; to WatchDog on WhatsApp to start.
            </p>
          ) : (
            <>
              {history.hasNextPage && (
                <div className="mb-3 text-center">
                  <button
                    type="button"
                    onClick={loadOlder}
                    disabled={history.isFetchingNextPage}
                    className="rounded-full bg-white/95 px-4 py-1.5 text-xs font-semibold text-[#008069] shadow-sm hover:bg-white disabled:opacity-60"
                  >
                    {history.isFetchingNextPage ? "Loading…" : "Show older messages"}
                  </button>
                </div>
              )}
              <p className="mx-auto mb-3 flex w-fit max-w-md items-start gap-1.5 rounded-lg bg-[#ffeecd] px-3 py-1.5 text-center text-[12px] leading-snug text-[#54656f] shadow-sm">
                <Lock aria-hidden className="mt-0.5 size-3 shrink-0" />
                Messages between you and WatchDog. Approvals are only taken from your confirmed number.
              </p>
              <ol className="space-y-1">
                {messages.map((m, i) => {
                  const day = dayKey(m.at);
                  const newDay = i === 0 || dayKey(messages[i - 1].at) !== day;
                  // Bubbles from the same side in a row are grouped: only the first one has the little tail.
                  const first = newDay || messages[i - 1].direction !== m.direction;
                  return (
                    <Fragment key={m.id}>
                      {newDay && (
                        <li className="sticky top-0 z-10 py-2 text-center" aria-label={dayLabel(m.at)}>
                          <span className="rounded-lg bg-white/95 px-3 py-1 text-[12px] font-medium text-[#54656f] shadow-sm">{dayLabel(m.at)}</span>
                        </li>
                      )}
                      <Bubble message={m} first={first} />
                    </Fragment>
                  );
                })}
              </ol>
            </>
          )}
        </div>

        {/* Where a reply would be typed: on the phone (said plainly instead of a box that does nothing). */}
        <footer className="flex items-center gap-2 bg-[#f0f2f5] px-3 py-2.5">
          <div className="flex min-h-10 flex-1 items-center rounded-full bg-white px-4 text-sm text-slate-500">Reply on WhatsApp on your phone</div>
          <span className="grid size-10 place-items-center rounded-full bg-[#00a884] text-white" aria-hidden>
            <WhatsAppIcon className="size-5" />
          </span>
        </footer>
      </div>
    </section>
  );
}

function Bubble({ message: m, first }: { message: HistoryItem; first: boolean }) {
  const mine = m.direction === "in"; // a message that came IN to WatchDog was sent by you
  const time = new Date(m.at).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
  return (
    <li className={`flex ${mine ? "justify-end" : "justify-start"} ${first ? "pt-1.5" : ""}`}>
      <div
        className={`relative max-w-[85%] rounded-lg px-2.5 pt-1.5 pb-1 text-[14.5px] leading-snug text-[#111b21] shadow-[0_1px_0.5px_rgba(11,20,26,0.13)] sm:max-w-[70%] ${
          mine ? "bg-[#d9fdd3]" : "bg-white"
        } ${first ? (mine ? "rounded-tr-none" : "rounded-tl-none") : ""}`}
      >
        {first && (
          <svg aria-hidden viewBox="0 0 8 10" className={`absolute top-0 h-2.5 w-2 ${mine ? "-right-2 text-[#d9fdd3]" : "-left-2 text-white"}`}>
            <path d={mine ? "M0 0H8L0 10Z" : "M8 0H0L8 10Z"} fill="currentColor" />
          </svg>
        )}
        {m.text ? (
          <p className="break-words whitespace-pre-wrap">
            {format(m.text)}
            {/* Room for the time, so it never sits on the last word. */}
            <span className="inline-block w-[68px]" aria-hidden />
          </p>
        ) : (
          <p className="flex items-center gap-1.5 pr-16 text-slate-600 italic">
            <Paperclip aria-hidden className="size-4" /> {m.kind}
          </p>
        )}
        <span className="absolute right-2 bottom-1 flex items-center gap-1 text-[11px] text-[#667781]">
          <time dateTime={m.at} title={new Date(m.at).toLocaleString()}>
            {time}
          </time>
          {!mine && <Ticks status={m.status} />}
        </span>
      </div>
    </li>
  );
}

/** What WhatsApp reported for a message WatchDog sent: a word for screen readers, the ticks for the eye. */
function Ticks({ status }: { status: string | null }) {
  switch (status) {
    case "read":
      return <CheckCheck aria-label="Read" className="size-4 text-[#53bdeb]" />;
    case "delivered":
      return <CheckCheck aria-label="Delivered" className="size-4" />;
    case "sent":
      return <Check aria-label="Sent" className="size-4" />;
    case "failed":
      return <CircleAlert aria-label="Not delivered" className="size-3.5 text-red-600" />;
    default:
      return <Clock3 aria-label="Sending" className="size-3" />;
  }
}

/** WhatsApp's own formatting: *bold*, _italic_, ~struck~, `code` and ```code```. Made of React elements, never HTML from the text. */
export function format(text: string): ReactNode[] {
  const parts: ReactNode[] = [];
  const pattern = /```([\s\S]+?)```|`([^`\n]+)`|\*([^*\n]+)\*|_([^_\n]+)_|~([^~\n]+)~/g;
  let last = 0;
  let match: RegExpExecArray | null;
  let key = 0;
  while ((match = pattern.exec(text))) {
    if (match.index > last) parts.push(text.slice(last, match.index));
    const [, block, code, bold, italic, struck] = match;
    if (block !== undefined || code !== undefined) {
      parts.push(
        <code key={key++} className="rounded bg-black/5 px-1 font-mono text-[13px]">
          {block ?? code}
        </code>,
      );
    } else if (bold !== undefined) parts.push(<strong key={key++}>{bold}</strong>);
    else if (italic !== undefined) parts.push(<em key={key++}>{italic}</em>);
    else parts.push(<s key={key++}>{struck}</s>);
    last = pattern.lastIndex;
  }
  if (last < text.length) parts.push(text.slice(last));
  return parts;
}

function dayKey(at: string): string {
  const d = new Date(at);
  return `${d.getFullYear()}-${d.getMonth()}-${d.getDate()}`;
}

/** "Today", "Yesterday", or the date (with the weekday in the last week), like WhatsApp. */
function dayLabel(at: string): string {
  const d = new Date(at);
  const today = new Date();
  const start = (x: Date) => new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime();
  const days = Math.round((start(today) - start(d)) / 86_400_000);
  if (days === 0) return "Today";
  if (days === 1) return "Yesterday";
  if (days > 1 && days < 7) return d.toLocaleDateString([], { weekday: "long" });
  return d.toLocaleDateString([], { day: "numeric", month: "long", year: "numeric" });
}

/** The number with its middle hidden (the page may be on a shared screen). */
function maskPhone(phone: string): string {
  const digits = phone.replace(/\s/g, "");
  return digits.length > 7 ? `${digits.slice(0, 4)} ••• ${digits.slice(-4)}` : digits;
}

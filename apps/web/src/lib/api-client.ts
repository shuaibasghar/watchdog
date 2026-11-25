import { SseParser, type SseEvent } from "@/lib/sse";
import { getSupabase } from "@/lib/supabase/client";

/** An error answer from the API, or status 0 when the API could not be reached at all. */
export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

type RequestOptions = {
  method?: "GET" | "POST" | "PUT" | "PATCH" | "DELETE";
  body?: unknown;
};

/** FastAPI sends {detail: "text"} or, for validation errors, {detail: [{msg: "..."}, ...]}. */
function readDetail(payload: unknown, fallback: string): string {
  const detail = (payload as { detail?: unknown } | null)?.detail;
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) {
    const messages = detail
      .map((item) => (item as { msg?: unknown }).msg)
      .filter((msg): msg is string => typeof msg === "string")
      // FastAPI prefixes messages from our own validators with this; users do not need it.
      .map((msg) => msg.replace(/^Value error, /, ""));
    if (messages.length > 0) return messages.join(", ");
  }
  return fallback;
}

/** Call the WatchDog API as the logged-in user (their access token goes in the header). */
export async function apiFetch<T>(path: string, options: RequestOptions = {}): Promise<T> {
  // Written out in full: Next.js replaces it at build time.
  const base = process.env.NEXT_PUBLIC_API_URL;
  if (!base) throw new Error("NEXT_PUBLIC_API_URL must be set in apps/web/.env.local");

  const { data } = await getSupabase().auth.getSession();
  const token = data.session?.access_token;

  const headers: Record<string, string> = {};
  if (token) headers.Authorization = `Bearer ${token}`;
  if (options.body !== undefined) headers["Content-Type"] = "application/json";

  let response: Response;
  try {
    response = await fetch(`${base}${path}`, {
      method: options.method ?? "GET",
      headers,
      body: options.body !== undefined ? JSON.stringify(options.body) : undefined,
    });
  } catch {
    throw new ApiError(0, "Cannot reach the server. Check that the API is running.");
  }

  const payload: unknown = await response.json().catch(() => null);
  if (!response.ok) {
    throw new ApiError(response.status, readDetail(payload, `Request failed (${response.status})`));
  }
  return payload as T;
}

/**
 * POST to an endpoint that answers with server-sent events and call `onEvent` for each one as it arrives.
 * A refusal before the stream opens (a limit, a site that is not yours) is an ordinary error answer and becomes an ApiError,
 * exactly like `apiFetch`. Stopping the signal stops the reading.
 */
export async function apiStream(path: string, body: unknown, onEvent: (event: SseEvent) => void, signal?: AbortSignal): Promise<void> {
  const base = process.env.NEXT_PUBLIC_API_URL;
  if (!base) throw new Error("NEXT_PUBLIC_API_URL must be set in apps/web/.env.local");

  const { data } = await getSupabase().auth.getSession();
  const token = data.session?.access_token;
  const headers: Record<string, string> = { "Content-Type": "application/json", Accept: "text/event-stream" };
  if (token) headers.Authorization = `Bearer ${token}`;

  let response: Response;
  try {
    response = await fetch(`${base}${path}`, { method: "POST", headers, body: JSON.stringify(body), signal });
  } catch {
    throw new ApiError(0, "Cannot reach the server. Check that the API is running.");
  }
  if (!response.ok) {
    const payload: unknown = await response.json().catch(() => null);
    throw new ApiError(response.status, readDetail(payload, `Request failed (${response.status})`));
  }
  if (!response.body) throw new ApiError(0, "The server did not send a stream.");

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  const parser = new SseParser();
  try {
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      // `stream: true` keeps a character that is split between two chunks together.
      for (const event of parser.push(decoder.decode(value, { stream: true }))) onEvent(event);
    }
  } catch {
    if (signal?.aborted) return;
    throw new ApiError(0, "The connection was lost before the answer was complete.");
  } finally {
    parser.end();
    reader.releaseLock();
  }
}

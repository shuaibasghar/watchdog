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
  method?: "GET" | "POST";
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

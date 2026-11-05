import { createClient, type SupabaseClient } from "@supabase/supabase-js";

let client: SupabaseClient | null = null;

/**
 * The browser's Supabase client, created on first use (not at import time, so the build and
 * server rendering never need the keys). It uses the public anon key; what a logged-in user
 * can read is limited by row level security in the database.
 */
export function getSupabase(): SupabaseClient {
  if (client) return client;

  // These must be written out in full: Next.js replaces them at build time.
  const url = process.env.NEXT_PUBLIC_SUPABASE_URL;
  const anonKey = process.env.NEXT_PUBLIC_SUPABASE_ANON_KEY;
  if (!url || !anonKey) {
    throw new Error(
      "NEXT_PUBLIC_SUPABASE_URL and NEXT_PUBLIC_SUPABASE_ANON_KEY must be set in apps/web/.env.local",
    );
  }

  client = createClient(url, anonKey);
  return client;
}

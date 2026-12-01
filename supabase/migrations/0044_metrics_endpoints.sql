-- Per sample: the busiest endpoints (method + path) with how many requests answered fine, with a 4xx and with a 5xx, and the rare endpoints
-- that carry a telling word (sign-up, login, checkout...). Read out of the access log by the collector, paths only (no query string, address or
-- user agent). The agent adds them up over a window to answer "which API is hit most", "did anyone sign up". Deleted with the sample.
alter table public.metrics
  add column top_endpoints jsonb check (top_endpoints is null or (jsonb_typeof(top_endpoints) = 'array' and jsonb_array_length(top_endpoints) <= 30));

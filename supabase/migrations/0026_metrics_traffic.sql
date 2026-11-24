-- How much traffic the site got in the window a sample covers, counted by the collector from the access log.
-- Only a count, the length of the window and the busiest path (no query string): no addresses, no agents.
-- Null when no access log is set or the window was unknown (the first cycle).
alter table public.metrics
  add column requests integer check (requests >= 0),
  add column request_seconds integer check (request_seconds between 1 and 3600),
  add column top_path text check (char_length(top_path) <= 200),
  add column top_path_requests integer check (top_path_requests >= 0),
  add constraint metrics_top_path_within_total check (top_path_requests is null or requests is null or top_path_requests <= requests);

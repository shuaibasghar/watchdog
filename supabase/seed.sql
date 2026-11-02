-- Demo data for local development. Safe to run more than once (re-running refreshes the demo site).
-- Only the SHA-256 hash of the collector token is stored here; the plain token goes in .env
-- as COLLECTOR_TOKEN. Do not use this tenant, site or token in production.

insert into public.tenants (id, name)
values ('00000000-0000-0000-0000-000000000001', 'Demo Tenant')
on conflict (id) do nothing;

insert into public.sites (id, tenant_id, name, url, collector_token_hash, settings)
values (
  '00000000-0000-0000-0000-0000000000a1',
  '00000000-0000-0000-0000-000000000001',
  'Demo Site',
  'http://localhost:8081',
  'ff938fabee416a31be4565a0d1d1fc2434c3e934d750f8f0c60fa84d7fcd396c',
  '{"runtime": "docker", "proxy": "none", "containers": ["watchdog-demo-site"]}'::jsonb
)
on conflict (id) do update set
  url = excluded.url,
  collector_token_hash = excluded.collector_token_hash,
  settings = excluded.settings;

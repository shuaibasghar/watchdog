# Deploying WatchDog (API and dashboard on one VPS)

One address serves both: `https://<DOMAIN>/` is the dashboard and `https://<DOMAIN>/api/` is the API (Caddy removes the `/api`
prefix before the API sees it). The dashboard and the API are on the same origin, so there is no CORS to configure.

1. **DNS:** an A record for `<DOMAIN>` (for example `watchdog.developershuaib.tech`) pointing at the VPS address.
2. **Server (Ubuntu):** `apt update && apt install -y git ufw`, install Docker with `curl -fsSL https://get.docker.com | sh`, then
   `ufw allow 22 && ufw allow 80 && ufw allow 443 && ufw --force enable`. Reboot if the server asks for it.
3. **Code:** `git clone <repo> watchdog && cd watchdog`.
4. **`.env`** in the repo root: the values from your laptop's `.env` (Supabase, OpenAI, WhatsApp) plus
   `DOMAIN=<DOMAIN>`, `NEXT_PUBLIC_SUPABASE_URL` and `NEXT_PUBLIC_SUPABASE_ANON_KEY` (the same values as in `apps/web/.env`).
   For the assistant you can add `OPENAI_API_KEY` and/or `ANTHROPIC_API_KEY` (Claude): the provider and the model are then chosen in
   the dashboard under Settings, "Assistant model". Only the keys live here, and a provider without a key cannot be picked.
   Never set `DEV_SHOW_PHONE_CODES` or `FAULT_TOKEN` here. Keep it private: `chmod 600 .env`.
5. **Start:** `docker compose --env-file .env -f infra/prod/docker-compose.yml up -d --build` (the first build takes a few minutes).
6. **Check:** `curl https://<DOMAIN>/api/health` answers `{"status":"ok"}` and `https://<DOMAIN>/` shows the login page.
   `docker logs watchdog-api` (or `watchdog-web`, `watchdog-caddy`) shows errors, if any.
7. **Update later:** `git pull` then step 5 again. A change to a `NEXT_PUBLIC_*` value needs the rebuild of step 5.

Addresses to use elsewhere:
- Meta's WhatsApp webhook: `https://<DOMAIN>/api/whatsapp/webhook`.
- Collector install (the dashboard prints the whole command, with the token): `WD_API_URL=https://<DOMAIN>/api`.

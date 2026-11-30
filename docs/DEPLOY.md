# Deploying WatchDog (API on one VPS, dashboard on Vercel)

1. **DNS:** an A record `api.<your domain>` pointing at the VPS address.
2. **Server (Ubuntu):** `apt update && apt install -y git ufw`, install Docker with `curl -fsSL https://get.docker.com | sh`, then
   `ufw allow 22 && ufw allow 80 && ufw allow 443 && ufw --force enable`. Reboot if the server asks for it.
3. **Code:** `git clone <repo> watchdog && cd watchdog`.
4. **`.env`** in the repo root (copy the values from your laptop's `.env`) plus:
   `API_DOMAIN=api.<your domain>` and `WEB_ORIGIN=https://<the dashboard address>`.
   Never set `DEV_SHOW_PHONE_CODES` or `FAULT_TOKEN` here. Keep it private: `chmod 600 .env`.
5. **Start:** `docker compose --env-file .env -f infra/prod/docker-compose.yml up -d --build`.
6. **Check:** `curl https://api.<your domain>/health` answers `{"status":"ok"}`; `docker logs watchdog-api` shows errors, if any.
7. **Dashboard (Vercel):** import the repo, root directory `apps/web`, and set `NEXT_PUBLIC_API_URL=https://api.<your domain>`,
   `NEXT_PUBLIC_SUPABASE_URL`, `NEXT_PUBLIC_SUPABASE_ANON_KEY`, `NEXT_PUBLIC_DATA_SOURCE=live`. Then put the Vercel address in the
   server's `WEB_ORIGIN` and run step 5 again.
8. **Update later:** `git pull` then step 5 again.

Meta's WhatsApp webhook is `https://api.<your domain>/whatsapp/webhook`. The collector installer command comes from the dashboard.

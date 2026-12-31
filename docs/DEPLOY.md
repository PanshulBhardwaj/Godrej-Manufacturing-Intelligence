# Putting the app online

**State on 27 December 2026: not deployed.** The production start sequence was run and tested without a container (PostgreSQL 16, Python 3.12, locked packages, restricted user). The container image itself has not been built yet, because the development workspace cannot download base images.

The app needs a server that is always on: the schedules run inside it. A static host (Netlify, GitHub Pages) cannot run it.

## What you need
1. An account at a host, with billing if the plan needs it. Look up the current price before you agree.
2. The code in a GitHub repository. Keep it **private**.
3. A name and a password for the first administrator (12 characters or more, with letters and a number). Type them only into the host's own form or into `.env` on the server. Never into a chat or into the code.

## Option A: Render (least work)
1. Render > New > Blueprint > choose the repository. It reads `render.yaml`: one web service, one PostgreSQL database, one small disk.
2. It asks for `FIRST_ADMIN_NAME` and `FIRST_ADMIN_PASSWORD`. Fill them in and apply.
3. When the service is live, open its address, sign in, and open `/api/health/ready`. It must show `"database":true,"scheduler":true`.
4. Remove `FIRST_ADMIN_PASSWORD` later if you like. It is used only while no administrator exists.

Do not use a plan that sleeps when idle: the schedules would stop. Turn on the database backups that the host offers.

## Option B: your own Linux server with Docker
```
cp .env.example .env        # fill in the passwords
docker compose up -d --build                      # only reachable on the server itself, port 8080
docker compose --profile https up -d --build      # with a domain: set DOMAIN in .env, open ports 80 and 443
```
A copy of the database is written to `./backups` every day and the last 7 are kept. Copy them to another machine as well.

Restore always into a new, empty database, never over the one in use:
`docker compose exec db createdb -U godrej gmi_restored`, then `docker compose exec -T db pg_restore -U godrej --no-owner --exit-on-error -d gmi_restored < backups/<file>.dump`.
Start the app against `gmi_restored`, look at it, and only then switch `DATABASE_URL`. Backups that are checked on restore, and a rehearsal: [BACKUP_RECOVERY_REPORT.md](BACKUP_RECOVERY_REPORT.md).

## What changes in a pilot or production (`ENVIRONMENT=pilot` or `ENVIRONMENT=production`)
* Demo data is never created, whatever `AUTO_SEED_DEMO` says, and "Reset demo data" is refused. Simulated and real records cannot mix.
* A misspelled `ENVIRONMENT` stops the start instead of quietly running without sign-in.
* Settings > People and access offers a two-person rule: whoever makes a proposal cannot approve it.
* The app refuses to start without a first administrator, and nobody can switch sign-in off.
* Every request needs a session. The cookie cannot be read by scripts and is sent only over HTTPS and only from the app's own pages.
* The API documentation pages are off. Security headers and HTTPS-only are on. Logs are one JSON line per event.

## Rules
* Run **one** instance. Two would both run the schedules.
* `ADMIN_TOKEN` is not needed. Leave it empty.
* Before real company data goes in: get permission, use a dataset of its own, and set each person's datasets under Settings.
* The limit on sign-in tries per address trusts the address reported by the proxy in front. The lock per person (5 wrong passwords, 15 minutes) does not depend on it.

## Update and go back
Update: push, and let the host rebuild. Database changes run on start and only add tables. To go back, redeploy the previous commit; the older code ignores the new tables.

## Check after every deployment
1. `/api/health/ready` shows both values true.
2. In a private window, the start page asks for a sign-in.
3. Command Centre > Check again finishes.
4. Settings > This installation shows Deployed and Running.

# Maintenance Work Manager — Telegram Bot + Web Dashboard

## Architecture
```
Telegram app ⇄ Telegram servers ──webhook──▶ FastAPI (Render/Railway)
                                              ├─ python-telegram-bot (conversations, inline keyboards, 08:00 job)
                                              ├─ REST API  /api/stats /api/tasks  (manager token required)
                                              ├─ /dashboard  (Bootstrap + Chart.js, mobile friendly)
                                              └─ SQLAlchemy async ⇄ PostgreSQL (users, tasks, task_updates, task_remarks)
```
Local/dev: `USE_WEBHOOK=0` → bot uses long polling, no public URL needed.

## Folder structure
```
maintenance-bot/
├─ app/ config.py · db.py · models.py · services.py (KPIs, tokens) · bot.py (all flows) · main.py (FastAPI)
├─ static/dashboard.html
├─ schema.sql · requirements.txt · Dockerfile · docker-compose.yml · .env.example
```

## Bot commands / flows
| Action | How |
|---|---|
| Register | `/start` → type name (first user, or IDs in `ADMIN_TELEGRAM_IDS`, becomes Admin; others Technician) |
| Assign | ➕ Assign Task → title → description → type → area → assignee → priority → due (buttons or DD-MM-YYYY) |
| Work | Task card buttons: ▶ Start Work · ✏ Update (progress % + remarks) · ⏸ Hold (Material/Vendor/Shutdown/Resume) · ✅ Close (remark + hours) |
| Lists | 📋 My Tasks (also ✏ / ✅ menu buttons), `/search MT-000125` |
| Managers | `/dashboard`, `/team`, 🌐 web dashboard link (valid 12 h) |
| Admin | `/users`, `/setrole <telegram_id> <Role>` |

## API (manager token `?t=` from the bot's dashboard button)
`GET /api/stats` · `GET /api/tasks?status=&assignee=&area=&limit=` · `GET /api/tasks/MT-000125` · `GET /health`

## Security
* Telegram ID = identity; unregistered users can't do anything.
* Technicians/Engineers see and act only on tasks assigned to or by them; Managers/Admins see all.
* Web dashboard and API need a signed, expiring token issued only to Managers/Admins; webhook URL contains a secret.

## Deploy — Render
1. Create bot in Telegram **@BotFather** → copy token.
2. Push this folder to GitHub.
3. Render → **New PostgreSQL** (copy *Internal Database URL*).
4. Render → **New Web Service** → *Docker* runtime → the repo. Health check path `/health`.
5. Add env vars (see `.env.example`): `BOT_TOKEN`, `DATABASE_URL`, `BASE_URL` (your onrender URL), `USE_WEBHOOK=1`, `WEBHOOK_SECRET`, `SECRET_KEY`, `TIMEZONE`.
6. Deploy. Open the bot → `/start`. Tables are created automatically.
> Free Render web services sleep when idle → use a paid instance (or Railway) so the 08:00 reminder and webhook stay reliable.

## Deploy — Railway
New Project → Deploy from GitHub (Dockerfile detected) → Add PostgreSQL plugin → set the same variables (`DATABASE_URL` = reference variable of the plugin) → Generate Domain → set `BASE_URL`.

## Local
```
cp .env.example .env   # set BOT_TOKEN, SECRET_KEY, USE_WEBHOOK=0
docker compose up --build
```

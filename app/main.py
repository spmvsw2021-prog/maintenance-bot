import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse
from sqlalchemy import select
from telegram import BotCommand, Update

from . import config as C, services as S
from .bot import build_app
from .db import Session, engine
from .models import Base, Task, User

logging.basicConfig(level=logging.INFO)
logging.getLogger("httpx").setLevel(logging.WARNING)  # keep bot token out of logs
tg = build_app(C.USE_WEBHOOK)


@asynccontextmanager
async def lifespan(_):
    async with engine.begin() as c:
        await c.run_sync(Base.metadata.create_all)
    await tg.initialize()
    await tg.start()
    await tg.bot.set_my_commands([
        BotCommand("start", "Register / main menu"), BotCommand("assign", "Assign a task"),
        BotCommand("mytasks", "My open tasks"), BotCommand("search", "Search task, e.g. /search MT-000125"),
        BotCommand("dashboard", "Manager dashboard"), BotCommand("pending", "Pending tasks table (managers)"),
        BotCommand("team", "Team summary"),
        BotCommand("cancel", "Cancel current action")])
    if C.USE_WEBHOOK:
        await tg.bot.set_webhook(f"{C.BASE_URL}/telegram/{C.WEBHOOK_SECRET}", drop_pending_updates=True)
    else:
        await tg.updater.start_polling(drop_pending_updates=True)
    yield
    if not C.USE_WEBHOOK:
        await tg.updater.stop()
    await tg.stop()
    await tg.shutdown()


app = FastAPI(title="Maintenance Work Manager", lifespan=lifespan)


@app.get("/health")
async def health():
    return {"ok": True}


@app.post("/telegram/{secret}")
async def telegram_hook(secret: str, request: Request):
    if secret != C.WEBHOOK_SECRET:
        raise HTTPException(403)
    await tg.process_update(Update.de_json(await request.json(), tg.bot))
    return {"ok": True}


async def manager(t: str = Query(...)) -> User:
    tid = S.verify_token(t)
    if tid is None:
        raise HTTPException(401, "Link expired - send /dashboard in the bot for a new one")
    async with Session() as s:
        u = (await s.execute(select(User).where(User.telegram_id == tid, User.active))).scalar_one_or_none()
    if not u or not S.is_mgr(u):
        raise HTTPException(403, "Managers only")
    return u


@app.get("/dashboard")
async def dashboard_page():
    return FileResponse(Path(__file__).parent.parent / "static" / "dashboard.html")


@app.get("/api/stats")
async def api_stats(_: User = Depends(manager)):
    async with Session() as s:
        return await S.stats(s)


@app.get("/api/tasks")
async def api_tasks(_: User = Depends(manager), status: str | None = None, assignee: str | None = None,
                    area: str | None = None, limit: int = Query(100, le=500)):
    q = select(Task).limit(limit)
    if status == "pending":
        q = q.where(Task.status != "Closed").order_by(Task.target_date.nulls_last(), Task.id)
    else:
        q = q.order_by(Task.id.desc())
        if status:
            q = q.where(Task.status == status)
    if area:
        q = q.where(Task.area == area)
    if assignee:
        q = q.where(Task.assignee.has(User.name == assignee))
    async with Session() as s:
        rows = (await s.execute(q)).scalars().all()
    return [{"code": t.code, "title": t.title, "type": t.task_type, "area": t.area, "priority": t.priority,
             "status": t.status, "progress": t.progress, "assignee": t.assignee.name, "assigner": t.assigner.name,
             "due": t.target_date, "closed": t.closure_date, "hours": t.actual_hours} for t in rows]


@app.get("/api/tasks/{code}")
async def api_task(code: str, _: User = Depends(manager)):
    async with Session() as s:
        t = await s.get(Task, int(code.upper().replace("MT-", "") or 0))
    if not t:
        raise HTTPException(404)
    return {"code": t.code, "title": t.title, "description": t.description, "type": t.task_type, "area": t.area,
            "priority": t.priority, "status": t.status, "progress": t.progress, "assignee": t.assignee.name,
            "assigner": t.assigner.name, "due": t.target_date, "closure_remark": t.closure_remark,
            "closed": t.closure_date, "hours": t.actual_hours}

import datetime as dt

from itsdangerous import BadSignature, URLSafeTimedSerializer
from sqlalchemy import case, func, select

from . import config as C
from .models import Task, User

_ser = URLSafeTimedSerializer(C.SECRET_KEY, salt="dashboard")
OPEN = Task.status != "Closed"


def make_token(tg_id: int) -> str:
    return _ser.dumps(tg_id)


def verify_token(token: str, max_age: int = 12 * 3600):
    try:
        return _ser.loads(token, max_age=max_age)
    except BadSignature:
        return None


def is_mgr(u: User) -> bool:
    return u.role in ("Admin", "Manager")


def now() -> dt.datetime:
    return dt.datetime.now(C.TZ)


def today() -> dt.date:
    return now().date()


async def _count(s, *conds) -> int:
    return (await s.execute(select(func.count()).select_from(Task).where(*conds))).scalar_one()


async def kpis(s) -> dict:
    t = today()
    return {
        "open": await _count(s, OPEN),
        "in_progress": await _count(s, Task.status == "In Progress"),
        "closed": await _count(s, Task.status == "Closed"),
        "due_today": await _count(s, OPEN, Task.target_date == t),
        "overdue": await _count(s, OPEN, Task.target_date < t),
        "waiting_material": await _count(s, Task.status == "Waiting Material"),
        "waiting_vendor": await _count(s, Task.status == "Waiting Vendor"),
        "waiting_shutdown": await _count(s, Task.status == "Waiting Shutdown"),
    }


async def team(s) -> list[dict]:
    month_start = dt.datetime.combine(today().replace(day=1), dt.time.min, tzinfo=C.TZ)
    q = (
        select(
            User.name, User.role,
            func.count(case((OPEN, 1))).label("open"),
            func.count(case((Task.status == "In Progress", 1))).label("in_progress"),
            func.count(case(((Task.status == "Closed") & (Task.closure_date >= month_start), 1))).label("closed_month"),
        )
        .select_from(User).outerjoin(Task, Task.assigned_to == User.id)
        .where(User.active).group_by(User.id).order_by(User.name)
    )
    return [dict(r._mapping) for r in (await s.execute(q)).all()]


async def _group(s, col, *conds) -> list[dict]:
    q = select(col, func.count()).where(*conds).group_by(col).order_by(func.count().desc())
    return [{"label": r[0], "count": r[1]} for r in (await s.execute(q)).all()]


async def stats(s) -> dict:
    eng = (
        select(User.name, func.count()).select_from(Task)
        .join(User, Task.assigned_to == User.id).where(OPEN)
        .group_by(User.name).order_by(func.count().desc())
    )
    month = func.to_char(Task.closure_date, "YYYY-MM")
    since = now() - dt.timedelta(days=366)
    monthly = select(month, func.count()).where(Task.status == "Closed", Task.closure_date >= since).group_by(month).order_by(month)
    overdue = (await s.execute(
        select(Task).where(OPEN, Task.target_date < today()).order_by(Task.target_date).limit(15)
    )).scalars().all()
    return {
        "kpis": await kpis(s),
        "engineers": [{"label": r[0], "count": r[1]} for r in (await s.execute(eng)).all()],
        "areas": await _group(s, Task.area),
        "types": await _group(s, Task.task_type),
        "monthly": [{"label": r[0], "count": r[1]} for r in (await s.execute(monthly)).all()],
        "team": await team(s),
        "overdue": [
            {"code": t.code, "title": t.title, "assignee": t.assignee.name, "due": t.target_date.isoformat(),
             "priority": t.priority, "status": t.status}
            for t in overdue
        ],
    }

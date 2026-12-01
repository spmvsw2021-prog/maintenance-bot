import datetime as dt
import io

from itsdangerous import BadSignature, URLSafeTimedSerializer
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from sqlalchemy import case, func, select

from . import config as C
from .models import Task, TaskRemark, TaskUpdate, User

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


# ───────────── filters & Excel export ─────────────
def task_filter(status=None, date_from=None, date_to=None, assignee=None, area=None):
    """status: all | pending | overdue | closed | any exact status. Dates filter on created date (local TZ)."""
    conds = []
    if status == "pending":
        conds.append(Task.status != "Closed")
    elif status == "overdue":
        conds += [Task.status != "Closed", Task.target_date < today()]
    elif status == "closed":
        conds.append(Task.status == "Closed")
    elif status and status != "all":
        conds.append(Task.status == status)
    if date_from:
        conds.append(Task.created_at >= dt.datetime.combine(date_from, dt.time.min, tzinfo=C.TZ))
    if date_to:
        conds.append(Task.created_at < dt.datetime.combine(date_to + dt.timedelta(days=1), dt.time.min, tzinfo=C.TZ))
    if assignee:
        conds.append(Task.assignee.has(User.name == assignee))
    if area:
        conds.append(Task.area == area)
    return conds


def loc(d):
    if not d:
        return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=dt.timezone.utc)
    return d.astimezone(C.TZ).replace(tzinfo=None)


def _style(ws, widths):
    for c in ws[1]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor="1F4E78")
        c.alignment = Alignment(vertical="center", wrap_text=True)
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions
    for i, w in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(i)].width = w


async def build_xlsx(s, conds) -> io.BytesIO:
    """Excel with 2 sheets: Tasks (one row per task) and Activity Log (every status/progress change + remark)."""
    tasks = (await s.execute(select(Task).where(*conds).order_by(Task.id))).scalars().all()
    wb = Workbook()
    ws = wb.active
    ws.title = "Tasks"
    ws.append(["Task ID", "Title", "Description", "Type", "Area", "Priority", "Assigned By", "Assigned To", "Created",
               "Target Date", "Status", "Progress %", "Started", "Closure Date", "Actual Hours", "Closure Remark", "Overdue"])
    t0 = today()
    for t in tasks:
        late = "Yes" if t.status != "Closed" and t.target_date and t.target_date < t0 else "No"
        ws.append([t.code, t.title, t.description, t.task_type, t.area, t.priority, t.assigner.name, t.assignee.name,
                   loc(t.created_at), t.target_date, t.status, t.progress, loc(t.start_time), loc(t.closure_date),
                   float(t.actual_hours) if t.actual_hours is not None else None, t.closure_remark, late])
        r = ws.max_row
        for col, fmt in ((9, "dd-mmm-yyyy hh:mm"), (10, "dd-mmm-yyyy"), (13, "dd-mmm-yyyy hh:mm"), (14, "dd-mmm-yyyy hh:mm")):
            ws.cell(row=r, column=col).number_format = fmt
    _style(ws, [11, 34, 40, 12, 13, 10, 16, 16, 18, 14, 17, 10, 18, 18, 12, 36, 9])

    by_id = {t.id: t for t in tasks}
    ev = []
    ups = (await s.execute(select(TaskUpdate, User.name).join(User, TaskUpdate.user_id == User.id)
                           .join(Task, TaskUpdate.task_id == Task.id).where(*conds))).all()
    for u, name in ups:
        if u.field == "created":
            act, det = "Created", "Task created"
        elif u.field == "status":
            act, det = "Status change", f"{u.old_value or '-'} → {u.new_value}"
        else:
            act, det = "Progress", f"{u.old_value}% → {u.new_value}%"
        ev.append((u.task_id, loc(u.created_at), name, act, det))
    rems = (await s.execute(select(TaskRemark, User.name).join(User, TaskRemark.user_id == User.id)
                            .join(Task, TaskRemark.task_id == Task.id).where(*conds))).all()
    for r_, name in rems:
        ev.append((r_.task_id, loc(r_.created_at), name, "Remark", r_.remark))
    ev.sort(key=lambda x: (x[0], x[1]))
    ws2 = wb.create_sheet("Activity Log")
    ws2.append(["Task ID", "Task Title", "When", "By", "Activity", "Detail"])
    for tid, when, who, act, det in ev:
        ws2.append([f"MT-{tid:06d}", by_id[tid].title if tid in by_id else "", when, who, act, det])
        ws2.cell(row=ws2.max_row, column=3).number_format = "dd-mmm-yyyy hh:mm"
    _style(ws2, [11, 34, 18, 16, 15, 60])
    bio = io.BytesIO()
    wb.save(bio)
    bio.seek(0)
    return bio

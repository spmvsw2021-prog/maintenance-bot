import datetime as dt
import html
import logging
import re

from sqlalchemy import func, select
from telegram import InlineKeyboardButton as Btn, InlineKeyboardMarkup as Markup, ReplyKeyboardMarkup
from telegram.constants import ParseMode
from telegram.ext import (Application, CallbackQueryHandler, CommandHandler, ContextTypes,
                          ConversationHandler, MessageHandler, filters)

from . import config as C, services as S
from .db import Session
from .models import AREAS, PRIORITIES, ROLES, TYPES, Task, TaskRemark, TaskUpdate, User

log = logging.getLogger(__name__)
H = ParseMode.HTML
e = html.escape
END = ConversationHandler.END

MENU = ReplyKeyboardMarkup(
    [["➕ Assign Task", "📋 My Tasks"], ["✏ Update Task", "✅ Close Task"], ["🔍 Search Task", "📊 Dashboard"]],
    resize_keyboard=True,
)
MENU_RE = r"^(➕ Assign Task|📋 My Tasks|✏ Update Task|✅ Close Task|🔍 Search Task|📊 Dashboard)$"
TXT = filters.TEXT & ~filters.COMMAND & ~filters.Regex(MENU_RE)
ICON = {"Critical": "🔴", "High": "🟠", "Medium": "🟡", "Low": "🟢"}

TITLE, DESC, TYPE, AREA, TO, PRIO, DUE = range(7)
PROG, REM = range(10, 12)
CREM, CHRS = range(20, 22)


# ───────────── helpers ─────────────
async def me(s, update) -> User | None:
    return (await s.execute(select(User).where(User.telegram_id == update.effective_user.id, User.active))).scalar_one_or_none()


async def not_reg(update):
    await update.effective_message.reply_text("Please send /start to register first.")


def can_edit(u: User, t: Task) -> bool:
    return S.is_mgr(u) or u.id in (t.assigned_to, t.assigned_by)


def grid(items, prefix, cols=2):
    b = [Btn(i, callback_data=f"{prefix}:{i}") for i in items]
    return Markup([b[i:i + cols] for i in range(0, len(b), cols)])


def fdate(d):
    return d.strftime("%d-%b-%Y") if d else "-"


def card(t: Task) -> str:
    late = " ⚠️ <b>OVERDUE</b>" if t.status != "Closed" and t.target_date and t.target_date < S.today() else ""
    return (f"<b>{t.code}</b> · {e(t.title)}\n"
            f"{ICON[t.priority]} {t.priority} · {t.task_type} · {t.area}\n"
            f"👤 {e(t.assignee.name)}  (by {e(t.assigner.name)})\n"
            f"📅 Due {fdate(t.target_date)}{late}\n📌 {t.status} · {t.progress}%")


def full_card(t: Task) -> str:
    s = card(t) + f"\n\n📝 {e(t.description or '-')}\n🕒 Created {fdate(t.created_at)}"
    if t.start_time:
        s += f"\n▶ Started {t.start_time.astimezone(C.TZ):%d-%b %H:%M}"
    if t.status == "Closed":
        s += (f"\n✅ Closed {t.closure_date.astimezone(C.TZ):%d-%b-%Y} · {float(t.actual_hours or 0):g} h"
              f"\n💬 {e(t.closure_remark or '-')}")
    return s


def task_kb(t: Task):
    if t.status == "Closed":
        return None
    return Markup([
        [Btn("▶ Start Work", callback_data=f"start:{t.id}"), Btn("✏ Update", callback_data=f"upd:{t.id}")],
        [Btn("⏸ Hold", callback_data=f"hold:{t.id}"), Btn("✅ Close", callback_data=f"close:{t.id}")],
    ])


async def pick(update):
    q = update.callback_query
    await q.answer()
    try:
        await q.edit_message_reply_markup(None)
    except Exception:
        pass
    return q.data.split(":", 1)[1], q.message


def parse_date(text):
    for f in ("%d-%m-%Y", "%d/%m/%Y", "%d-%m-%y", "%d/%m/%y"):
        try:
            return dt.datetime.strptime(text.strip(), f).date()
        except ValueError:
            pass


async def cancel(update, ctx):
    ctx.user_data.clear()
    await update.effective_message.reply_text("Cancelled. Choose an option 👇", reply_markup=MENU)
    return END


# ───────────── registration & admin ─────────────
async def cmd_start(update, ctx):
    async with Session() as s:
        u = await me(s, update)
    if u:
        return await update.message.reply_text(f"👋 Welcome back, <b>{e(u.name)}</b> ({u.role})", parse_mode=H, reply_markup=MENU)
    ctx.user_data["await"] = "name"
    await update.message.reply_text("👋 Welcome to <b>Maintenance Work Manager</b>.\nType your full name to register:", parse_mode=H)


async def cmd_users(update, ctx):
    async with Session() as s:
        u = await me(s, update)
        if not u or u.role != "Admin":
            return await update.message.reply_text("⛔ Admin only.")
        rows = (await s.execute(select(User).order_by(User.name))).scalars().all()
    lines = [f"• {e(r.name)} — {r.role} — <code>{r.telegram_id}</code>" for r in rows]
    await update.message.reply_text("👥 <b>Users</b>\n" + "\n".join(lines) +
                                    "\n\nChange role: /setrole &lt;telegram_id&gt; &lt;Admin|Manager|Engineer|Technician&gt;", parse_mode=H)


async def cmd_setrole(update, ctx):
    async with Session() as s:
        u = await me(s, update)
        if not u or u.role != "Admin":
            return await update.message.reply_text("⛔ Admin only.")
        if len(ctx.args) != 2 or not ctx.args[0].isdigit() or ctx.args[1].capitalize() not in ROLES:
            return await update.message.reply_text("Usage: /setrole <telegram_id> <Admin|Manager|Engineer|Technician>")
        target = (await s.execute(select(User).where(User.telegram_id == int(ctx.args[0])))).scalar_one_or_none()
        if not target:
            return await update.message.reply_text("User not found. Use /users.")
        target.role = ctx.args[1].capitalize()
        await s.commit()
    await update.message.reply_text(f"✅ {e(target.name)} is now {target.role}", parse_mode=H)


# ───────────── assign task ─────────────
async def as_entry(update, ctx):
    async with Session() as s:
        if not await me(s, update):
            await not_reg(update)
            return END
    ctx.user_data["new"] = {}
    await update.effective_message.reply_text("➕ <b>New Task</b> (send /cancel to stop)\n\n1/7 · Task Title?", parse_mode=H)
    return TITLE


async def as_title(update, ctx):
    ctx.user_data["new"]["title"] = update.message.text.strip()[:200]
    await update.message.reply_text("2/7 · Task Description?")
    return DESC


async def as_desc(update, ctx):
    ctx.user_data["new"]["description"] = update.message.text.strip()
    await update.message.reply_text("3/7 · Task Type?", reply_markup=grid(TYPES, "ty", 3))
    return TYPE


async def as_type(update, ctx):
    v, m = await pick(update)
    ctx.user_data["new"]["task_type"] = v
    await m.reply_text(f"Type: <b>{v}</b>\n4/7 · Area?", parse_mode=H, reply_markup=grid(AREAS, "ar", 3))
    return AREA


async def as_area(update, ctx):
    v, m = await pick(update)
    ctx.user_data["new"]["area"] = v
    async with Session() as s:
        users = (await s.execute(select(User).where(User.active).order_by(User.name))).scalars().all()
    kb = Markup([[Btn(f"{u.name} · {u.role}", callback_data=f"as:{u.id}")] for u in users])
    await m.reply_text(f"Area: <b>{v}</b>\n5/7 · Assign To?", parse_mode=H, reply_markup=kb)
    return TO


async def as_to(update, ctx):
    v, m = await pick(update)
    ctx.user_data["new"]["to"] = int(v)
    kb = Markup([[Btn(f"{ICON[p]} {p}", callback_data=f"pr:{p}") for p in PRIORITIES[:2]],
                 [Btn(f"{ICON[p]} {p}", callback_data=f"pr:{p}") for p in PRIORITIES[2:]]])
    await m.reply_text("6/7 · Priority?", reply_markup=kb)
    return PRIO


async def as_prio(update, ctx):
    v, m = await pick(update)
    ctx.user_data["new"]["priority"] = v
    kb = Markup([[Btn("Today", callback_data="due:0"), Btn("Tomorrow", callback_data="due:1")],
                 [Btn("In 3 days", callback_data="due:3"), Btn("In 7 days", callback_data="due:7")]])
    await m.reply_text(f"Priority: <b>{v}</b>\n7/7 · Due Date? Tap one or type DD-MM-YYYY", parse_mode=H, reply_markup=kb)
    return DUE


async def as_due_cb(update, ctx):
    v, _ = await pick(update)
    return await finish_assign(update, ctx, S.today() + dt.timedelta(days=int(v)))


async def as_due_txt(update, ctx):
    d = parse_date(update.message.text)
    if not d or d < S.today():
        await update.message.reply_text("Please type a valid future date as DD-MM-YYYY (or tap a button above).")
        return DUE
    return await finish_assign(update, ctx, d)


async def finish_assign(update, ctx, due):
    n = ctx.user_data.pop("new")
    async with Session() as s:
        u = await me(s, update)
        a = await s.get(User, n["to"])
        t = Task(title=n["title"], description=n["description"], task_type=n["task_type"], area=n["area"],
                 priority=n["priority"], target_date=due, status="Open", progress=0, assigner=u, assignee=a)
        s.add(t)
        await s.flush()
        s.add(TaskUpdate(task_id=t.id, user_id=u.id, field="created", new_value="Open"))
        await s.commit()
    await update.effective_message.reply_text(f"✅ Task <b>{t.code}</b> created and sent to {e(a.name)}", parse_mode=H, reply_markup=MENU)
    if a.telegram_id != update.effective_user.id:
        text = (f"🔔 <b>NEW TASK ASSIGNED</b>\n\n<b>Task ID:</b>\n{t.code}\n\n<b>Task:</b>\n{e(t.title)}\n\n"
                f"<b>Assigned By:</b>\n{e(u.name)}\n\n<b>Priority:</b>\n{ICON[t.priority]} {t.priority}\n\n"
                f"<b>Due Date:</b>\n{fdate(due)}")
        try:
            await ctx.bot.send_message(a.telegram_id, text, parse_mode=H, reply_markup=task_kb(t))
        except Exception as ex:
            log.warning("notify failed: %s", ex)
            await update.effective_message.reply_text("⚠️ Couldn't notify the assignee – they must open the bot and press /start.")
    return END


# ───────────── status: start / hold ─────────────
async def set_status(update, tid, new):
    q = update.callback_query
    async with Session() as s:
        u = await me(s, update)
        t = await s.get(Task, tid)
        if not u or not t or not can_edit(u, t):
            return await q.answer("⛔ Not allowed", show_alert=True)
        if t.status == "Closed":
            return await q.answer("Task already closed", show_alert=True)
        old, t.status = t.status, new
        if new == "In Progress" and not t.start_time:
            t.start_time = S.now()
        s.add(TaskUpdate(task_id=t.id, user_id=u.id, field="status", old_value=old, new_value=new))
        await s.commit()
    await q.answer()
    await q.message.reply_text(f"✅ <b>Work Started</b> — {t.code}" if new == "In Progress" else f"⏸ {t.code} → <b>{new}</b>", parse_mode=H)


async def on_start_work(update, ctx):
    await set_status(update, int(update.callback_query.data.split(":")[1]), "In Progress")


async def on_hold(update, ctx):
    q = update.callback_query
    tid = q.data.split(":")[1]
    await q.answer()
    kb = Markup([[Btn("📦 Waiting Material", callback_data=f"st:{tid}:Waiting Material")],
                 [Btn("🏭 Waiting Vendor", callback_data=f"st:{tid}:Waiting Vendor")],
                 [Btn("🛑 Waiting Shutdown", callback_data=f"st:{tid}:Waiting Shutdown")],
                 [Btn("▶ Resume work", callback_data=f"st:{tid}:In Progress")]])
    await q.message.reply_text("Select status:", reply_markup=kb)


async def on_st(update, ctx):
    _, tid, new = update.callback_query.data.split(":", 2)
    await set_status(update, int(tid), new)


# ───────────── update progress ─────────────
async def upd_entry(update, ctx):
    q = update.callback_query
    await q.answer()
    ctx.user_data["tid"] = int(q.data.split(":")[1])
    await q.message.reply_text("Progress % ? (0-100)")
    return PROG


async def upd_prog(update, ctx):
    txt = update.message.text.strip().rstrip("%")
    if not txt.isdigit() or not 0 <= int(txt) <= 100:
        await update.message.reply_text("Please enter a number between 0 and 100.")
        return PROG
    ctx.user_data["prog"] = int(txt)
    await update.message.reply_text("Remarks ?")
    return REM


async def upd_rem(update, ctx):
    tid, prog = ctx.user_data.pop("tid"), ctx.user_data.pop("prog")
    async with Session() as s:
        u = await me(s, update)
        t = await s.get(Task, tid)
        if not u or not t or not can_edit(u, t) or t.status == "Closed":
            await update.message.reply_text("⛔ Can't update this task.", reply_markup=MENU)
            return END
        old, t.progress = t.progress, prog
        if t.status == "Open" and prog > 0:
            t.status, t.start_time = "In Progress", t.start_time or S.now()
            s.add(TaskUpdate(task_id=tid, user_id=u.id, field="status", old_value="Open", new_value="In Progress"))
        s.add(TaskUpdate(task_id=tid, user_id=u.id, field="progress", old_value=str(old), new_value=str(prog), progress=prog))
        s.add(TaskRemark(task_id=tid, user_id=u.id, remark=update.message.text.strip()))
        await s.commit()
    await update.message.reply_text(f"✅ {t.code} updated → {prog}%", reply_markup=MENU)
    return END


# ───────────── close task ─────────────
async def cl_entry(update, ctx):
    q = update.callback_query
    await q.answer()
    ctx.user_data["tid"] = int(q.data.split(":")[1])
    await q.message.reply_text("Closure Remark ?")
    return CREM


async def cl_rem(update, ctx):
    ctx.user_data["crem"] = update.message.text.strip()
    await update.message.reply_text("Actual Hours Spent ? (e.g. 2.5)")
    return CHRS


async def cl_hrs(update, ctx):
    try:
        hrs = float(update.message.text.strip().replace(",", "."))
        assert 0 <= hrs <= 9999
    except (ValueError, AssertionError):
        await update.message.reply_text("Please enter hours as a number, e.g. 2.5")
        return CHRS
    tid, rem = ctx.user_data.pop("tid"), ctx.user_data.pop("crem")
    async with Session() as s:
        u = await me(s, update)
        t = await s.get(Task, tid)
        if not u or not t or not can_edit(u, t) or t.status == "Closed":
            await update.message.reply_text("⛔ Can't close this task.", reply_markup=MENU)
            return END
        old = t.status
        t.status, t.progress, t.closure_remark, t.closure_date, t.actual_hours = "Closed", 100, rem, S.now(), hrs
        s.add(TaskUpdate(task_id=tid, user_id=u.id, field="status", old_value=old, new_value="Closed", progress=100))
        s.add(TaskRemark(task_id=tid, user_id=u.id, remark=f"[Closure] {rem}"))
        await s.commit()
    await update.message.reply_text(f"✅ <b>{t.code} closed</b>\nHours: {hrs:g} · {fdate(S.today())}", parse_mode=H, reply_markup=MENU)
    if t.assigner.id != u.id:
        try:
            await ctx.bot.send_message(t.assigner.telegram_id, f"✅ <b>{t.code}</b> closed by {e(u.name)}\n{e(t.title)}\n💬 {e(rem)}", parse_mode=H)
        except Exception as ex:
            log.warning("notify failed: %s", ex)
    return END


# ───────────── my tasks / search ─────────────
async def show_tasks(update, ctx):
    async with Session() as s:
        u = await me(s, update)
        if not u:
            return await not_reg(update)
        rows = (await s.execute(select(Task).where(Task.assigned_to == u.id, Task.status != "Closed")
                                .order_by(Task.target_date.nulls_last(), Task.id).limit(20))).scalars().all()
    m = update.effective_message
    if not rows:
        return await m.reply_text("🎉 No open tasks. You're all caught up!", reply_markup=MENU)
    await m.reply_text(f"📋 <b>My Tasks</b> — {len(rows)} open", parse_mode=H, reply_markup=MENU)
    for t in rows:
        await m.reply_text(card(t), parse_mode=H, reply_markup=task_kb(t))


async def do_search(update, text):
    m = re.search(r"(\d+)", text)
    if not m:
        return await update.effective_message.reply_text("Send a task ID like MT-000125")
    async with Session() as s:
        u = await me(s, update)
        if not u:
            return await not_reg(update)
        t = await s.get(Task, int(m.group(1)))
    if not t or not (S.is_mgr(u) or u.id in (t.assigned_to, t.assigned_by)):
        return await update.effective_message.reply_text("Task not found (or not yours).")
    await update.effective_message.reply_text(full_card(t), parse_mode=H, reply_markup=task_kb(t))


async def cmd_search(update, ctx):
    if ctx.args:
        return await do_search(update, " ".join(ctx.args))
    ctx.user_data["await"] = "search"
    await update.effective_message.reply_text("🔍 Send the Task ID (e.g. MT-000125)")


# ───────────── dashboards ─────────────
STAT = {"Open": "O", "In Progress": "IP", "Waiting Material": "WM", "Waiting Vendor": "WV", "Waiting Shutdown": "WS"}
PR = {"Critical": "C", "High": "H", "Medium": "M", "Low": "L"}
PAGE = 15


def clip(s, n):
    s = (s or "").replace("\n", " ")
    return s if len(s) <= n else s[: n - 1] + "…"


def pending_table(rows):
    today = S.today()
    head = f"{'ID':<6} {'Task':<14} {'Owner':<8} {'Due':<7} P St"
    lines = [head, "-" * len(head)]
    for t in rows:
        due = t.target_date.strftime("%d-%b") if t.target_date else "-"
        if t.target_date and t.target_date < today:
            due += "!"
        owner = clip((t.assignee.name.split() or ["?"])[0], 8)
        lines.append(f"{t.id:06d} {clip(t.title, 14):<14} {owner:<8} {due:<7} {PR[t.priority]} {STAT[t.status]}")
    return "<pre>" + e("\n".join(lines)) + "</pre>"


async def pending_page(s, flt, page):
    conds = [Task.status != "Closed"]
    if flt == "over":
        conds.append(Task.target_date < S.today())
    total = (await s.execute(select(func.count()).select_from(Task).where(*conds))).scalar_one()
    rows = (await s.execute(select(Task).where(*conds).order_by(Task.target_date.nulls_last(), Task.id)
                            .limit(PAGE).offset(page * PAGE))).scalars().all()
    return rows, total


def pending_view(rows, total, flt, page):
    pages = max(1, -(-total // PAGE))
    title = "⚠️ <b>Overdue Tasks</b>" if flt == "over" else "📋 <b>Pending Tasks</b>"
    body = pending_table(rows) if rows else "\n🎉 Nothing here.\n"
    legend = "<i>Codes: O=Open IP=In Progress WM/WV/WS=Waiting Material/Vendor/Shutdown · P=C/H/M/L priority · ! = overdue</i>"
    text = f"{title} — {total} (page {page + 1}/{pages})\n{body}{legend}"
    nav = []
    if page > 0:
        nav.append(Btn("◀ Prev", callback_data=f"pd:{flt}:{page - 1}"))
    if page + 1 < pages:
        nav.append(Btn("Next ▶", callback_data=f"pd:{flt}:{page + 1}"))
    other = ("over", "⚠️ Overdue only") if flt == "all" else ("all", "📋 All pending")
    kb = Markup(([nav] if nav else []) + [[Btn(other[1], callback_data=f"pd:{other[0]}:0")]])
    return text, kb


async def send_pending(update, flt="all", page=0, edit=False):
    async with Session() as s:
        u = await me(s, update)
        if not u:
            return await not_reg(update)
        if not S.is_mgr(u):
            return await update.effective_message.reply_text("⛔ Managers/Admins only.")
        rows, total = await pending_page(s, flt, page)
    text, kb = pending_view(rows, total, flt, page)
    if edit:
        try:
            await update.callback_query.edit_message_text(text, parse_mode=H, reply_markup=kb)
        except Exception as ex:
            log.info("edit skipped: %s", ex)
    else:
        await update.effective_message.reply_text(text, parse_mode=H, reply_markup=kb)


async def cmd_pending(update, ctx):
    flt = "over" if ctx.args and ctx.args[0].lower().startswith("over") else "all"
    await send_pending(update, flt, 0)


async def on_pd(update, ctx):
    q = update.callback_query
    _, flt, page = q.data.split(":")
    await q.answer()
    await send_pending(update, flt, int(page), edit=True)


async def send_xlsx(update, scope):
    async with Session() as s:
        u = await me(s, update)
        if not u:
            return await not_reg(update)
        if not S.is_mgr(u):
            return await update.effective_message.reply_text("⛔ Managers/Admins only.")
        bio = await S.build_xlsx(s, S.task_filter(scope))
    await update.effective_message.reply_document(
        document=bio, filename=f"maintenance-{scope}-{S.today():%Y%m%d}.xlsx",
        caption=f"📥 {scope.title()} tasks (Sheet 1: Tasks · Sheet 2: Activity Log)")


async def cmd_export(update, ctx):
    scope = ctx.args[0].lower() if ctx.args else "all"
    await send_xlsx(update, scope if scope in ("all", "pending", "closed") else "all")


async def on_xl(update, ctx):
    q = update.callback_query
    await q.answer("Preparing Excel…")
    await send_xlsx(update, q.data.split(":")[1])


async def cmd_dashboard(update, ctx):
    async with Session() as s:
        u = await me(s, update)
        if not u:
            return await not_reg(update)
        if not S.is_mgr(u):
            return await update.effective_message.reply_text("⛔ Dashboard is for Managers/Admins. Use 📋 My Tasks.")
        k = await S.kpis(s)
    items = [("Open Tasks", k["open"]), ("In Progress", k["in_progress"]), ("Closed", k["closed"]),
             ("Due Today", k["due_today"]), ("Overdue", k["overdue"]), ("Waiting Material", k["waiting_material"]),
             ("Waiting Vendor", k["waiting_vendor"]), ("Waiting Shutdown", k["waiting_shutdown"])]
    head = f"{'Metric':<18}{'Count':>5}"
    body = "\n".join([head, "-" * len(head)] + [f"{n:<18}{v:>5}" for n, v in items])
    rows_kb = []
    if C.BASE_URL.startswith("https"):
        rows_kb.append([Btn("🌐 Open Web Dashboard", url=f"{C.BASE_URL}/dashboard?t={S.make_token(u.telegram_id)}")])
    rows_kb.append([Btn("📥 Excel: All", callback_data="xl:all"), Btn("📥 Excel: Pending", callback_data="xl:pending")])
    kb = Markup(rows_kb)
    await update.effective_message.reply_text(f"📊 <b>Dashboard</b>\n<pre>{e(body)}</pre>", parse_mode=H, reply_markup=kb)
    await send_pending(update, "all", 0)


async def cmd_team(update, ctx):
    async with Session() as s:
        u = await me(s, update)
        if not u:
            return await not_reg(update)
        if not S.is_mgr(u):
            return await update.message.reply_text("⛔ Managers/Admins only.")
        rows = await S.team(s)
    head = f"{'Engineer':<12}{'Open':>5}{'IP':>4}{'Done/mo':>8}"
    lines = [head, "-" * len(head)] + [f"{clip(r['name'], 11):<12}{r['open']:>5}{r['in_progress']:>4}{r['closed_month']:>8}" for r in rows]
    await update.message.reply_text("👥 <b>Team</b>\n<pre>" + e("\n".join(lines)) +
                                    "</pre><i>Open = all unclosed · IP = In Progress · Done/mo = closed this month</i>", parse_mode=H)


# ───────────── free text ─────────────
async def on_text(update, ctx):
    mode, text = ctx.user_data.pop("await", None), update.message.text.strip()
    if mode == "name":
        async with Session() as s:
            first = (await s.execute(select(func.count()).select_from(User))).scalar_one() == 0
            role = "Admin" if first or update.effective_user.id in C.ADMIN_IDS else "Technician"
            s.add(User(telegram_id=update.effective_user.id, name=text[:100], role=role))
            await s.commit()
        await update.message.reply_text(f"✅ Registered as <b>{e(text)}</b> ({role}).", parse_mode=H, reply_markup=MENU)
    elif mode == "search":
        await do_search(update, text)
    else:
        await update.message.reply_text("Use the menu 👇", reply_markup=MENU)


# ───────────── daily reminder ─────────────
async def daily(ctx: ContextTypes.DEFAULT_TYPE):
    async with Session() as s:
        users = (await s.execute(select(User).where(User.active))).scalars().all()
        for u in users:
            tasks = (await s.execute(select(Task).where(Task.assigned_to == u.id, Task.status != "Closed")
                                     .order_by(Task.target_date.nulls_last()))).scalars().all()
            if not tasks:
                continue
            lines = [f"• <b>{t.code}</b> {e(t.title)} — {fdate(t.target_date)}" +
                     (" ⚠️" if t.target_date and t.target_date < S.today() else "") for t in tasks[:25]]
            more = f"\n…and {len(tasks) - 25} more" if len(tasks) > 25 else ""
            try:
                await ctx.bot.send_message(u.telegram_id, f"☀️ <b>Good Morning, {e(u.name)}</b>\n\nYour Pending Tasks:\n" +
                                           "\n".join(lines) + more + f"\n\n<b>Total Pending: {len(tasks)}</b>", parse_mode=H)
            except Exception as ex:
                log.warning("reminder failed for %s: %s", u.telegram_id, ex)


# ───────────── wiring ─────────────
async def on_error(update, ctx):
    log.exception("handler error", exc_info=ctx.error)


def register(app: Application):
    fb = [CommandHandler("cancel", cancel), MessageHandler(filters.Regex(MENU_RE), cancel)]
    app.add_handler(ConversationHandler(
        entry_points=[CommandHandler("assign", as_entry), MessageHandler(filters.Regex(r"^➕ Assign Task$"), as_entry)],
        states={TITLE: [MessageHandler(TXT, as_title)], DESC: [MessageHandler(TXT, as_desc)],
                TYPE: [CallbackQueryHandler(as_type, pattern="^ty:")], AREA: [CallbackQueryHandler(as_area, pattern="^ar:")],
                TO: [CallbackQueryHandler(as_to, pattern="^as:")], PRIO: [CallbackQueryHandler(as_prio, pattern="^pr:")],
                DUE: [CallbackQueryHandler(as_due_cb, pattern="^due:"), MessageHandler(TXT, as_due_txt)]},
        fallbacks=fb, allow_reentry=True))
    app.add_handler(ConversationHandler(
        entry_points=[CallbackQueryHandler(upd_entry, pattern=r"^upd:\d+$")],
        states={PROG: [MessageHandler(TXT, upd_prog)], REM: [MessageHandler(TXT, upd_rem)]},
        fallbacks=fb, allow_reentry=True))
    app.add_handler(ConversationHandler(
        entry_points=[CallbackQueryHandler(cl_entry, pattern=r"^close:\d+$")],
        states={CREM: [MessageHandler(TXT, cl_rem)], CHRS: [MessageHandler(TXT, cl_hrs)]},
        fallbacks=fb, allow_reentry=True))

    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CommandHandler("users", cmd_users))
    app.add_handler(CommandHandler("setrole", cmd_setrole))
    app.add_handler(CommandHandler(["dashboard", "weblink"], cmd_dashboard))
    app.add_handler(CommandHandler("team", cmd_team))
    app.add_handler(CommandHandler("pending", cmd_pending))
    app.add_handler(CommandHandler("export", cmd_export))
    app.add_handler(CallbackQueryHandler(on_xl, pattern=r"^xl:(all|pending|closed)$"))
    app.add_handler(CallbackQueryHandler(on_pd, pattern=r"^pd:(all|over):\d+$"))
    app.add_handler(CommandHandler("search", cmd_search))
    app.add_handler(CommandHandler("mytasks", show_tasks))
    app.add_handler(MessageHandler(filters.Regex(r"^(📋 My Tasks|✏ Update Task|✅ Close Task)$"), show_tasks))
    app.add_handler(MessageHandler(filters.Regex(r"^🔍 Search Task$"), cmd_search))
    app.add_handler(MessageHandler(filters.Regex(r"^📊 Dashboard$"), cmd_dashboard))
    app.add_handler(CallbackQueryHandler(on_start_work, pattern=r"^start:\d+$"))
    app.add_handler(CallbackQueryHandler(on_hold, pattern=r"^hold:\d+$"))
    app.add_handler(CallbackQueryHandler(on_st, pattern=r"^st:\d+:"))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, on_text))
    app.add_error_handler(on_error)
    app.job_queue.run_daily(daily, time=dt.time(8, 0, tzinfo=C.TZ), name="daily-reminder")


def build_app(webhook: bool) -> Application:
    b = Application.builder().token(C.BOT_TOKEN)
    if webhook:
        b = b.updater(None)
    app = b.build()
    register(app)
    return app

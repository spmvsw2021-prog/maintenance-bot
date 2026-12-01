import datetime as dt

from sqlalchemy import BigInteger, Date, DateTime, ForeignKey, Numeric, String, Text, func
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

ROLES = ["Admin", "Manager", "Engineer", "Technician"]
TYPES = ["Breakdown", "PM", "CBM", "Utility", "Safety", "Project", "CAPA", "Audit", "Kaizen", "Improvement"]
AREAS = ["MCCB", "Utility", "Facility", "DG", "Compressor", "Transformer", "Production", "Safety"]
PRIORITIES = ["Critical", "High", "Medium", "Low"]
STATUSES = ["Open", "In Progress", "Waiting Material", "Waiting Vendor", "Waiting Shutdown", "Closed"]


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    telegram_id: Mapped[int] = mapped_column(BigInteger, unique=True)
    name: Mapped[str] = mapped_column(String(100))
    role: Mapped[str] = mapped_column(String(20), default="Technician")
    active: Mapped[bool] = mapped_column(default=True)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Task(Base):
    __tablename__ = "tasks"
    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(200))
    description: Mapped[str | None] = mapped_column(Text)
    task_type: Mapped[str] = mapped_column(String(20))
    area: Mapped[str] = mapped_column(String(20))
    priority: Mapped[str] = mapped_column(String(10))
    assigned_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    assigned_to: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    target_date: Mapped[dt.date | None] = mapped_column(Date, index=True)
    status: Mapped[str] = mapped_column(String(20), default="Open", index=True)
    progress: Mapped[int] = mapped_column(default=0)
    start_time: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    closure_remark: Mapped[str | None] = mapped_column(Text)
    closure_date: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    actual_hours: Mapped[float | None] = mapped_column(Numeric(7, 2))

    assigner = relationship("User", foreign_keys=[assigned_by], lazy="joined")
    assignee = relationship("User", foreign_keys=[assigned_to], lazy="joined")

    @property
    def code(self) -> str:
        return f"MT-{self.id:06d}"


class TaskUpdate(Base):
    __tablename__ = "task_updates"
    id: Mapped[int] = mapped_column(primary_key=True)
    task_id: Mapped[int] = mapped_column(ForeignKey("tasks.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    field: Mapped[str] = mapped_column(String(30))
    old_value: Mapped[str | None] = mapped_column(String(200))
    new_value: Mapped[str | None] = mapped_column(String(200))
    progress: Mapped[int | None] = mapped_column()
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class TaskRemark(Base):
    __tablename__ = "task_remarks"
    id: Mapped[int] = mapped_column(primary_key=True)
    task_id: Mapped[int] = mapped_column(ForeignKey("tasks.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    remark: Mapped[str] = mapped_column(Text)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

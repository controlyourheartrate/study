import enum
from datetime import date, datetime, timezone

from sqlalchemy import JSON, Date, DateTime, Enum, ForeignKey, Integer, String, Text, TypeDecorator
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class UTCDateTime(TypeDecorator):
    """Timestamps are UTC-aware in and out, on Postgres and SQLite alike.
    Expiry math must never depend on which database is underneath."""

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if value is not None and value.tzinfo is not None:
            value = value.astimezone(timezone.utc)
        return value

    def process_result_value(self, value, dialect):
        if value is not None and value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value


class Base(DeclarativeBase):
    type_annotation_map = {dict: JSON, list: JSON}


class OverrideKind(str, enum.Enum):
    climate_hold = "climate_hold"
    sleep_target = "sleep_target"
    evening = "evening"


class OverrideStatus(str, enum.Enum):
    active = "active"           # in force, will revert at expires_at
    expired = "expired"         # expiry reached, revert confirmed sent
    cancelled = "cancelled"     # user cancelled early, revert sent
    superseded = "superseded"   # replaced by a newer override on the same target
    revert_failed = "revert_failed"  # expiry reached but revert not yet delivered — engine keeps retrying
    failed = "failed"           # never took effect (issue/confirm failed)


class CommandStatus(str, enum.Enum):
    pending = "pending"
    retrying = "retrying"
    confirmed = "confirmed"
    failed = "failed"


class Override(Base):
    """One bounded, expiring override. expires_at is NOT NULL by construction:
    there is no code path that creates an indefinite hold."""

    __tablename__ = "overrides"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[OverrideKind] = mapped_column(Enum(OverrideKind, native_enum=False))
    target: Mapped[str] = mapped_column(String(120))  # entity id / side key / "evening"
    payload: Mapped[dict] = mapped_column(JSON, default=dict)
    issued_by: Mapped[str] = mapped_column(String(80), default="family")
    issued_at: Mapped[datetime] = mapped_column(UTCDateTime())
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    status: Mapped[OverrideStatus] = mapped_column(
        Enum(OverrideStatus, native_enum=False), default=OverrideStatus.active, index=True
    )
    command_status: Mapped[CommandStatus | None] = mapped_column(
        Enum(CommandStatus, native_enum=False), nullable=True
    )
    command_attempts: Mapped[int] = mapped_column(Integer, default=0)
    revert_attempts: Mapped[int] = mapped_column(Integer, default=0)
    next_revert_attempt_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)

    events: Mapped[list["OverrideEvent"]] = relationship(
        back_populates="override", cascade="all, delete-orphan", order_by="OverrideEvent.at"
    )


class OverrideEvent(Base):
    """Append-only audit trail: who/what/when for the System screen."""

    __tablename__ = "override_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    override_id: Mapped[int] = mapped_column(ForeignKey("overrides.id"), index=True)
    at: Mapped[datetime] = mapped_column(UTCDateTime())
    event: Mapped[str] = mapped_column(String(60))
    detail: Mapped[dict] = mapped_column(JSON, default=dict)

    override: Mapped[Override] = relationship(back_populates="events")


class Snapshot(Base):
    """One curated house-state snapshot per day, for history views only."""

    __tablename__ = "snapshots"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    day: Mapped[date] = mapped_column(Date, unique=True, index=True)
    taken_at: Mapped[datetime] = mapped_column(UTCDateTime())
    payload: Mapped[dict] = mapped_column(JSON, default=dict)


class AppConfig(Base):
    __tablename__ = "app_config"

    key: Mapped[str] = mapped_column(String(80), primary_key=True)
    value: Mapped[dict] = mapped_column(JSON, default=dict)

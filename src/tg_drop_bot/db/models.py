from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship
from sqlalchemy.sql import func


class Base(DeclarativeBase):
    pass


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class KnownChannel(Base, TimestampMixin):
    __tablename__ = "known_channels"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    telegram_chat_id: Mapped[int] = mapped_column(
        BigInteger, unique=True, index=True, nullable=False
    )
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    username: Mapped[str | None] = mapped_column(String(255), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    bot_is_admin: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    giveaways: Mapped[list[Giveaway]] = relationship(back_populates="channel")


class Giveaway(Base, TimestampMixin):
    __tablename__ = "giveaways"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    status: Mapped[str] = mapped_column(String(32), default="draft", index=True, nullable=False)
    creator_user_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    channel_id: Mapped[int | None] = mapped_column(ForeignKey("known_channels.id"), nullable=True)
    title: Mapped[str | None] = mapped_column(String(255), nullable=True)
    post_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    post_text_entities: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB, nullable=True)
    terms_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    required_chats: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, default=list, server_default=text("'[]'::jsonb"), nullable=False,
    )
    image_file_id: Mapped[str | None] = mapped_column(String(512), nullable=True)
    winners_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    deadline_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    message_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    result_message_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    # Meaningful only for finished giveaways: pending -> drawn -> announced.
    results_state: Mapped[str] = mapped_column(
        String(32), default="announced", server_default="announced", nullable=False
    )
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    anti_abuse_enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    results_announced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    intake_closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    drain_alerted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    channel: Mapped[KnownChannel | None] = relationship(back_populates="giveaways")
    participants: Mapped[list[Participant]] = relationship(back_populates="giveaway")
    winners: Mapped[list[Winner]] = relationship(back_populates="giveaway")


class Participant(Base, TimestampMixin):
    __tablename__ = "participants"
    __table_args__ = (
        UniqueConstraint("giveaway_id", "user_id", name="uq_participants_giveaway_user"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    giveaway_id: Mapped[int] = mapped_column(ForeignKey("giveaways.id"), index=True, nullable=False)
    user_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    username: Mapped[str | None] = mapped_column(String(255), nullable=True)
    first_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    last_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    joined_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    captcha_passed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    captcha_response_ms: Mapped[int | None] = mapped_column(Integer)
    membership_status: Mapped[str] = mapped_column(String(32), default="member", nullable=False)
    membership_checked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    selection_weight: Mapped[float] = mapped_column(Float, default=1.0, server_default="1")
    selection_reason: Mapped[str] = mapped_column(
        String(64), default="unknown", server_default="unknown"
    )
    draw_excluded: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    exclusion_reason: Mapped[str | None] = mapped_column(Text)
    membership_next_check_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), index=True
    )

    giveaway: Mapped[Giveaway] = relationship(back_populates="participants")
    winner: Mapped[Winner | None] = relationship(back_populates="participant")


class HardGameAttempt(Base):
    __tablename__ = "hard_game_attempts"
    __table_args__ = (
        Index("ix_hard_game_top", "giveaway_id", "duration_ms", "user_id"),
        Index(
            "ix_hard_game_finish",
            "giveaway_id",
            "completed_at",
            "user_id",
            postgresql_where=text("completed_at IS NOT NULL"),
        ),
    )

    giveaway_id: Mapped[int] = mapped_column(
        ForeignKey("giveaways.id", ondelete="CASCADE"),
        primary_key=True,
    )
    user_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    attempt_key: Mapped[str] = mapped_column(String(64), nullable=False)
    attempts_used: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    transition_budget_applied: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false",
    )
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    duration_ms: Mapped[int | None] = mapped_column(Integer)


class Winner(Base, TimestampMixin):
    __tablename__ = "winners"
    __table_args__ = (
        UniqueConstraint("giveaway_id", "participant_id", name="uq_winners_participant"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    giveaway_id: Mapped[int] = mapped_column(ForeignKey("giveaways.id"), index=True, nullable=False)
    participant_id: Mapped[int] = mapped_column(ForeignKey("participants.id"), nullable=False)
    user_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    position: Mapped[int] = mapped_column(Integer, nullable=False)

    giveaway: Mapped[Giveaway] = relationship(back_populates="winners")
    participant: Mapped[Participant] = relationship(back_populates="winner")


class CaptchaChallenge(Base, TimestampMixin):
    __tablename__ = "captcha_challenges"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    giveaway_id: Mapped[int] = mapped_column(ForeignKey("giveaways.id"), index=True, nullable=False)
    user_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    answer_hash: Mapped[str] = mapped_column(String(128), nullable=False)
    captcha_sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="pending", index=True, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    cooldown_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    solved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class AuditLog(Base):
    __tablename__ = "audit_log"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    giveaway_id: Mapped[int | None] = mapped_column(
        ForeignKey("giveaways.id"), index=True, nullable=True
    )
    actor_user_id: Mapped[int | None] = mapped_column(BigInteger, index=True, nullable=True)
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class ParticipationFlow(Base):
    __tablename__ = "participation_flows"
    __table_args__ = (
        UniqueConstraint("giveaway_id", "user_id", name="uq_participation_flow_user"),
        Index("ix_participation_flows_user_id", "user_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    giveaway_id: Mapped[int] = mapped_column(ForeignKey("giveaways.id", ondelete="CASCADE"))
    user_id: Mapped[int] = mapped_column(BigInteger)
    user_profile: Mapped[dict[str, Any]] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(String(16))
    challenge_id: Mapped[int | None] = mapped_column(Integer)
    answer_hash: Mapped[str | None] = mapped_column(String(64))
    captcha_sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cooldown_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    attempts: Mapped[int] = mapped_column(Integer, default=0, server_default="0")


class ParticipationJob(Base):
    __tablename__ = "participation_jobs"
    __table_args__ = (
        Index("ix_participation_jobs_flow_id", "flow_id", "id"),
        Index("ix_participation_jobs_dispatch_at", "dispatch_at", "id"),
        Index(
            "ix_participation_jobs_unfinished",
            "kind",
            "dispatch_at",
            "id",
            postgresql_where=text("processed_at IS NULL OR reply_text IS NOT NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    update_id: Mapped[int] = mapped_column(BigInteger, unique=True)
    flow_id: Mapped[int] = mapped_column(ForeignKey("participation_flows.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(16))
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    available_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # dispatch_at is only an active lease; retry delays belong in available_at.
    dispatch_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    answer_hash: Mapped[str | None] = mapped_column(String(64))
    challenge_id: Mapped[int | None] = mapped_column(Integer)
    reply_text: Mapped[str | None] = mapped_column(Text)
    failures: Mapped[int] = mapped_column(Integer, default=0, server_default="0")


class MembershipEvent(Base):
    __tablename__ = "membership_events"
    __table_args__ = (
        Index("ix_membership_events_history", "channel_id", "user_id", "occurred_at"),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    update_id: Mapped[int] = mapped_column(BigInteger, unique=True)
    channel_id: Mapped[int] = mapped_column(ForeignKey("known_channels.id"))
    user_id: Mapped[int] = mapped_column(BigInteger)
    kind: Mapped[str] = mapped_column(String(16))
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class ChannelMembership(Base):
    __tablename__ = "channel_memberships"
    __table_args__ = (UniqueConstraint("channel_id", "user_id", name="uq_channel_membership_user"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    channel_id: Mapped[int] = mapped_column(ForeignKey("known_channels.id"))
    user_id: Mapped[int] = mapped_column(BigInteger)
    status: Mapped[str] = mapped_column(String(16))
    last_event_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_update_id: Mapped[int] = mapped_column(BigInteger)


class ChannelExclusion(Base):
    __tablename__ = "channel_exclusions"
    __table_args__ = (UniqueConstraint("channel_id", "user_id", name="uq_channel_exclusion_user"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    channel_id: Mapped[int] = mapped_column(ForeignKey("known_channels.id"))
    user_id: Mapped[int] = mapped_column(BigInteger)
    reason: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    evidence_event_id: Mapped[int | None] = mapped_column(ForeignKey("membership_events.id"))


class ChannelExclusionPeriod(Base):
    __tablename__ = "channel_exclusion_periods"
    __table_args__ = (Index("ix_exclusion_period_history", "channel_id", "user_id", "started_at"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    channel_id: Mapped[int] = mapped_column(ForeignKey("known_channels.id"))
    user_id: Mapped[int] = mapped_column(BigInteger)
    reason: Mapped[str] = mapped_column(Text)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

"""Database models for Krikbuzz Live.

Tables: users, matches, players, innings, match_states, balls, predictions,
chat_messages. The leaderboard is derived from scored predictions, so points
can never be awarded twice by updating a duplicate table.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def new_uuid() -> str:
    return str(uuid.uuid4())


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    email: Mapped[str] = mapped_column(String(320), unique=True, index=True, nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    role: Mapped[str] = mapped_column(String(20), nullable=False, default="fan")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class Match(Base):
    __tablename__ = "matches"

    id: Mapped[str] = mapped_column(String(50), primary_key=True)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    team_home: Mapped[str] = mapped_column(String(80), nullable=False)
    team_away: Mapped[str] = mapped_column(String(80), nullable=False)
    venue: Mapped[str] = mapped_column(String(160), nullable=False)
    match_info: Mapped[str] = mapped_column(String(255), nullable=False)
    overs_per_innings: Mapped[int] = mapped_column(Integer, nullable=False, default=5)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    players: Mapped[list["Player"]] = relationship(back_populates="match", cascade="all, delete-orphan")
    state: Mapped["MatchState | None"] = relationship(
        back_populates="match", cascade="all, delete-orphan", uselist=False
    )


class Player(Base):
    __tablename__ = "players"
    __table_args__ = (UniqueConstraint("match_id", "team", "batting_order", name="uq_player_team_order"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    match_id: Mapped[str] = mapped_column(ForeignKey("matches.id", ondelete="CASCADE"), nullable=False, index=True)
    team: Mapped[str] = mapped_column(String(80), nullable=False)
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    role: Mapped[str] = mapped_column(String(30), nullable=False)  # batter | wicketkeeper | all-rounder | bowler
    batting_order: Mapped[int] = mapped_column(Integer, nullable=False)  # 0-based position in batting line-up
    bowling_order: Mapped[int | None] = mapped_column(Integer, nullable=True)  # 0-based among bowlers

    match: Mapped[Match] = relationship(back_populates="players")


class Innings(Base):
    """Summary row for every innings ever played (kept across match cycles)."""

    __tablename__ = "innings"
    __table_args__ = (UniqueConstraint("match_id", "cycle", "innings_number", name="uq_innings_identity"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    match_id: Mapped[str] = mapped_column(ForeignKey("matches.id", ondelete="CASCADE"), nullable=False, index=True)
    cycle: Mapped[int] = mapped_column(Integer, nullable=False)
    innings_number: Mapped[int] = mapped_column(Integer, nullable=False)
    batting_team: Mapped[str] = mapped_column(String(80), nullable=False)
    bowling_team: Mapped[str] = mapped_column(String(80), nullable=False)
    runs: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    wickets: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    legal_balls: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    target: Mapped[int | None] = mapped_column(Integer, nullable=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="live")  # live | completed
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class MatchState(Base):
    """Authoritative live state and sequence counter for a match.

    One row per match. Every delivery locks this row with SELECT ... FOR UPDATE,
    increments last_seq and writes the new state in the same transaction.
    """

    __tablename__ = "match_states"

    match_id: Mapped[str] = mapped_column(
        ForeignKey("matches.id", ondelete="CASCADE"), primary_key=True
    )
    last_seq: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    cycle: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    innings: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="live")

    # Current innings totals
    runs: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    wickets: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    legal_balls: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    current_over: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    balls_in_over: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    over_has_delivery: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    # Positions in the batting line-up (0-based) and the current bowler
    striker_pos: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    non_striker_pos: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    next_batter_pos: Mapped[int] = mapped_column(Integer, nullable=False, default=2)
    bowler_id: Mapped[int | None] = mapped_column(ForeignKey("players.id"), nullable=True)

    # Innings 2 context
    target: Mapped[int | None] = mapped_column(Integer, nullable=True)
    first_innings_runs: Mapped[int | None] = mapped_column(Integer, nullable=True)
    first_innings_wickets: Mapped[int | None] = mapped_column(Integer, nullable=True)
    first_innings_balls: Mapped[int | None] = mapped_column(Integer, nullable=True)
    last_result: Mapped[str | None] = mapped_column(String(255), nullable=True)

    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )

    match: Mapped[Match] = relationship(back_populates="state")


class Ball(Base):
    """One persisted delivery. ``ball_number`` is the legal-ball slot (1..6)."""

    __tablename__ = "balls"
    __table_args__ = (
        UniqueConstraint("match_id", "seq", name="uq_ball_match_seq"),
        Index("ix_ball_match_seq", "match_id", "seq"),
        Index("ix_ball_match_cycle_innings", "match_id", "cycle", "innings"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    match_id: Mapped[str] = mapped_column(ForeignKey("matches.id", ondelete="CASCADE"), nullable=False)
    cycle: Mapped[int] = mapped_column(Integer, nullable=False)
    innings: Mapped[int] = mapped_column(Integer, nullable=False)
    seq: Mapped[int] = mapped_column(Integer, nullable=False)

    over_number: Mapped[int] = mapped_column(Integer, nullable=False)
    ball_number: Mapped[int] = mapped_column(Integer, nullable=False)

    batter_id: Mapped[int | None] = mapped_column(ForeignKey("players.id"), nullable=True)
    bowler_id: Mapped[int | None] = mapped_column(ForeignKey("players.id"), nullable=True)
    batter: Mapped[str] = mapped_column(String(80), nullable=False)
    bowler: Mapped[str] = mapped_column(String(80), nullable=False)
    striker: Mapped[str] = mapped_column(String(80), nullable=False)
    non_striker: Mapped[str] = mapped_column(String(80), nullable=False)

    batter_runs: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    extras: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    extra_type: Mapped[str | None] = mapped_column(String(20), nullable=True)  # wide | noball
    runs: Mapped[int] = mapped_column(Integer, nullable=False, default=0)  # total runs from the delivery
    is_wicket: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    wicket_type: Mapped[str | None] = mapped_column(String(30), nullable=True)
    is_legal: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    # Snapshots so any ball can be replayed without reconstructing the innings.
    score: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    wickets: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    legal_balls_after: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    over_complete: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    innings_complete: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    match_complete: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    target: Mapped[int | None] = mapped_column(Integer, nullable=True)
    batting_team: Mapped[str] = mapped_column(String(80), nullable=False)
    bowling_team: Mapped[str] = mapped_column(String(80), nullable=False)
    result_summary: Mapped[str | None] = mapped_column(String(255), nullable=True)

    # AI commentary is filled asynchronously after the ball has been broadcast.
    commentary: Mapped[str | None] = mapped_column(Text, nullable=True)
    commentary_source: Mapped[str | None] = mapped_column(String(20), nullable=True)  # llm | fallback
    commentary_status: Mapped[str] = mapped_column(String(20), nullable=False, default="pending")
    commentary_updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class Prediction(Base):
    __tablename__ = "predictions"
    __table_args__ = (
        UniqueConstraint(
            "match_id", "cycle", "innings", "over_number", "user_id", name="uq_prediction_one_per_over"
        ),
        Index("ix_prediction_match_cycle", "match_id", "cycle", "innings", "over_number"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    match_id: Mapped[str] = mapped_column(ForeignKey("matches.id", ondelete="CASCADE"), nullable=False)
    cycle: Mapped[int] = mapped_column(Integer, nullable=False)
    innings: Mapped[int] = mapped_column(Integer, nullable=False)
    over_number: Mapped[int] = mapped_column(Integer, nullable=False)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    bucket: Mapped[str] = mapped_column(String(10), nullable=False)  # 0-5 | 6-10 | 11+
    points_awarded: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="pending")  # pending | scored | void
    actual_bucket: Mapped[str | None] = mapped_column(String(10), nullable=True)
    actual_runs: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    scored_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ChatMessage(Base):
    __tablename__ = "chat_messages"
    __table_args__ = (Index("ix_chat_match_id", "match_id", "id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    match_id: Mapped[str] = mapped_column(ForeignKey("matches.id", ondelete="CASCADE"), nullable=False)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    user_name: Mapped[str] = mapped_column(String(80), nullable=False)
    text: Mapped[str] = mapped_column(String(300), nullable=False)
    moderation_mode: Mapped[str] = mapped_column(String(20), nullable=False, default="fallback")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

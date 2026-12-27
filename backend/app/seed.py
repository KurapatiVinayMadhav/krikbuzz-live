"""Idempotent seeding of the always-live demo match and the optional admin user."""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .auth import hash_password, verify_password
from .config import Settings, get_settings
from .models import Innings, Match, MatchState, Player, User

DEMO_MATCH_ID = "demo"
HOME_TEAM = "Bengaluru Blazers"
AWAY_TEAM = "Hyderabad Hawks"

# Fictional players only. (name, role)
BLAZERS_SQUAD: list[tuple[str, str]] = [
    ("Arjun Rao", "batter"),
    ("Vikram Mehta", "batter"),
    ("Rohan Iyer", "batter"),
    ("Dev Malhotra", "wicketkeeper"),
    ("Karthik Nair", "batter"),
    ("Aditya Verma", "all-rounder"),
    ("Siddharth Jain", "all-rounder"),
    ("Kabir Sen", "bowler"),
    ("Rishi Kapoor", "bowler"),
    ("Naveen Pillai", "bowler"),
    ("Farhan Qureshi", "bowler"),
]

HAWKS_SQUAD: list[tuple[str, str]] = [
    ("Ishaan Khanna", "batter"),
    ("Rehan Malik", "batter"),
    ("Yash Thakur", "batter"),
    ("Manav Deshpande", "wicketkeeper"),
    ("Sameer Bhatia", "batter"),
    ("Aryan Kulkarni", "all-rounder"),
    ("Harsh Vora", "all-rounder"),
    ("Zaid Ansari", "bowler"),
    ("Varun Menon", "bowler"),
    ("Tejas Naik", "bowler"),
    ("Imran Sheikh", "bowler"),
]

DEMO_MATCH_INFO = "5-over exhibition · Automatic ball every 2.5s · Loops forever"


def _squad_rows(match_id: str, team: str, squad: list[tuple[str, str]]) -> list[Player]:
    rows: list[Player] = []
    bowling_order = 0
    for batting_order, (name, role) in enumerate(squad):
        can_bowl = role in {"bowler", "all-rounder"}
        rows.append(
            Player(
                match_id=match_id,
                team=team,
                name=name,
                role=role,
                batting_order=batting_order,
                bowling_order=bowling_order if can_bowl else None,
            )
        )
        if can_bowl:
            bowling_order += 1
    return rows


async def seed_demo_match(db: AsyncSession, settings: Settings | None = None) -> bool:
    """Create the demo match if it does not exist. Returns True when newly created."""
    settings = settings or get_settings()
    existing = await db.get(Match, DEMO_MATCH_ID)
    if existing is not None:
        return False

    match = Match(
        id=DEMO_MATCH_ID,
        name=f"{HOME_TEAM} vs {AWAY_TEAM}",
        team_home=HOME_TEAM,
        team_away=AWAY_TEAM,
        venue="Krikbuzz Arena, Bengaluru",
        match_info=DEMO_MATCH_INFO,
        overs_per_innings=settings.overs_per_innings,
    )
    db.add(match)
    await db.flush()

    db.add_all(_squad_rows(DEMO_MATCH_ID, HOME_TEAM, BLAZERS_SQUAD))
    db.add_all(_squad_rows(DEMO_MATCH_ID, AWAY_TEAM, HAWKS_SQUAD))
    await db.flush()

    first_bowler = await db.scalar(
        select(Player)
        .where(Player.match_id == DEMO_MATCH_ID, Player.team == AWAY_TEAM, Player.bowling_order == 0)
    )
    state = MatchState(
        match_id=DEMO_MATCH_ID,
        last_seq=0,
        cycle=1,
        innings=1,
        status="live",
        runs=0,
        wickets=0,
        legal_balls=0,
        current_over=1,
        balls_in_over=0,
        over_has_delivery=False,
        striker_pos=0,
        non_striker_pos=1,
        next_batter_pos=2,
        bowler_id=first_bowler.id if first_bowler else None,
    )
    db.add(state)
    db.add(
        Innings(
            match_id=DEMO_MATCH_ID,
            cycle=1,
            innings_number=1,
            batting_team=HOME_TEAM,
            bowling_team=AWAY_TEAM,
            status="live",
        )
    )
    await db.commit()
    return True


async def seed_admin(db: AsyncSession, settings: Settings | None = None) -> User | None:
    """Create (or reconcile) the demo admin from environment variables."""
    settings = settings or get_settings()
    if not settings.admin_email or not settings.admin_password:
        return None
    email = settings.admin_email.strip().lower()
    user = await db.scalar(select(User).where(User.email == email))
    if user is None:
        user = User(
            email=email,
            password_hash=hash_password(settings.admin_password),
            name=settings.admin_name,
            role="admin",
        )
        db.add(user)
    else:
        # The environment is the source of truth for the seeded admin account.
        user.role = "admin"
        if not verify_password(settings.admin_password, user.password_hash):
            user.password_hash = hash_password(settings.admin_password)
        user.name = settings.admin_name
    await db.commit()
    await db.refresh(user)
    return user


async def seed_all(db: AsyncSession, settings: Settings | None = None) -> None:
    await seed_demo_match(db, settings)
    await seed_admin(db, settings)

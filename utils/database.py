"""
utils/database.py

Postgres-backed persistence layer for Lucy, using Railway's Postgres plugin.

v3: fixed chat_memory pruning/history bugs, added relationship tier helpers.
"""

import os
import logging

import asyncpg

logger = logging.getLogger("lucy.database")

_pool: asyncpg.Pool | None = None

DEFAULT_PERSONALITY_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "personality_default.json",
)


SCHEMA = """
CREATE TABLE IF NOT EXISTS guild_settings (
    guild_id BIGINT PRIMARY KEY,
    log_channel_id BIGINT,
    chat_trigger_mode TEXT DEFAULT 'mention',
    chat_channel_id BIGINT,
    welcome_channel_id BIGINT,
    welcome_message TEXT,
    vent_channel_id BIGINT
);

CREATE TABLE IF NOT EXISTS member_events (
    id SERIAL PRIMARY KEY,
    guild_id BIGINT NOT NULL,
    user_id BIGINT NOT NULL,
    username TEXT,
    event_type TEXT NOT NULL,
    duration_seconds BIGINT,
    event_time TIMESTAMPTZ DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_member_events_guild_time
    ON member_events (guild_id, event_time DESC);

CREATE TABLE IF NOT EXISTS personality (
    guild_id BIGINT PRIMARY KEY,
    name TEXT DEFAULT 'Lucy',
    age TEXT DEFAULT '21',
    pronouns TEXT DEFAULT 'she/her',
    role TEXT DEFAULT 'Server admin assistant & friend to everyone here',
    traits TEXT DEFAULT '',
    backstory TEXT DEFAULT '',
    speaking_style TEXT DEFAULT '',
    boundaries TEXT DEFAULT ''
);

CREATE TABLE IF NOT EXISTS warnings (
    id SERIAL PRIMARY KEY,
    guild_id BIGINT NOT NULL,
    user_id BIGINT NOT NULL,
    moderator_id BIGINT NOT NULL,
    reason TEXT,
    created_at TIMESTAMPTZ DEFAULT now()
);

CREATE TABLE IF NOT EXISTS chat_memory (
    id SERIAL PRIMARY KEY,
    guild_id BIGINT NOT NULL,
    channel_id BIGINT NOT NULL,
    speaker_id BIGINT,
    speaker_name TEXT,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    created_at TIMESTAMPTZ DEFAULT now()
);

CREATE TABLE IF NOT EXISTS user_profiles (
    guild_id BIGINT NOT NULL,
    user_id BIGINT NOT NULL,
    username TEXT,
    display_name TEXT,
    message_count INT DEFAULT 0,
    first_seen TIMESTAMPTZ DEFAULT now(),
    last_seen TIMESTAMPTZ DEFAULT now(),
    notes TEXT DEFAULT '',
    relationship_score INT DEFAULT 0,
    preferred_language TEXT,
    response_style TEXT,
    voice_enabled BOOLEAN DEFAULT FALSE,
    voice_name TEXT DEFAULT 'en-IN-NeerjaNeural',
    PRIMARY KEY (guild_id, user_id)
);

CREATE TABLE IF NOT EXISTS feedback (
    id SERIAL PRIMARY KEY,
    guild_id BIGINT NOT NULL,
    user_id BIGINT NOT NULL,
    channel_id BIGINT NOT NULL,
    message_snippet TEXT,
    rating TEXT NOT NULL,
    note TEXT,
    created_at TIMESTAMPTZ DEFAULT now()
);

CREATE TABLE IF NOT EXISTS game_stats (
    guild_id BIGINT NOT NULL,
    user_id BIGINT NOT NULL,
    game TEXT NOT NULL,
    wins INT DEFAULT 0,
    losses INT DEFAULT 0,
    draws INT DEFAULT 0,
    PRIMARY KEY (guild_id, user_id, game)
);

CREATE TABLE IF NOT EXISTS economy (
    guild_id BIGINT NOT NULL,
    user_id BIGINT NOT NULL,
    balance INT DEFAULT 0,
    PRIMARY KEY (guild_id, user_id)
);

CREATE INDEX IF NOT EXISTS idx_chat_memory_guild_channel
    ON chat_memory (guild_id, channel_id, created_at DESC);
"""

MIGRATIONS = """
ALTER TABLE user_profiles ADD COLUMN IF NOT EXISTS username TEXT;
ALTER TABLE user_profiles ADD COLUMN IF NOT EXISTS preferred_language TEXT;
ALTER TABLE user_profiles ADD COLUMN IF NOT EXISTS response_style TEXT;
ALTER TABLE user_profiles ADD COLUMN IF NOT EXISTS relationship_score INT DEFAULT 0;
ALTER TABLE user_profiles ADD COLUMN IF NOT EXISTS voice_enabled BOOLEAN DEFAULT FALSE;
ALTER TABLE user_profiles ADD COLUMN IF NOT EXISTS voice_name TEXT DEFAULT 'en-IN-NeerjaNeural';
ALTER TABLE guild_settings ADD COLUMN IF NOT EXISTS vent_channel_id BIGINT;
"""


async def init_pool():
    global _pool
    dsn = os.getenv("DATABASE_URL") or os.getenv("DATABASE_PUBLIC_URL")
    if not dsn:
        raise RuntimeError("DATABASE_URL is not set.")
    if dsn.startswith("postgres://"):
        dsn = dsn.replace("postgres://", "postgresql://", 1)

    _pool = await asyncpg.create_pool(dsn=dsn, min_size=1, max_size=10)
    async with _pool.acquire() as conn:
        await conn.execute(SCHEMA)
        await conn.execute(MIGRATIONS)
    logger.info("Database pool initialized.")
    return _pool


async def close_pool():
    global _pool
    if _pool:
        await _pool.close()
        _pool = None


def _require_pool() -> asyncpg.Pool:
    if _pool is None:
        raise RuntimeError("Database pool not initialized")
    return _pool


# ---------------------------------------------------------------------------
# Guild settings
# ---------------------------------------------------------------------------

async def get_guild_settings(guild_id: int) -> dict:
    pool = _require_pool()
    async with pool.acquire() as conn:
        row = await conn.fetchrow("SELECT * FROM guild_settings WHERE guild_id = $1", guild_id)
        if row is None:
            await conn.execute("INSERT INTO guild_settings (guild_id) VALUES ($1) ON CONFLICT DO NOTHING", guild_id)
            row = await conn.fetchrow("SELECT * FROM guild_settings WHERE guild_id = $1", guild_id)
        return dict(row)


async def update_guild_setting(guild_id: int, **kwargs):
    if not kwargs:
        return
    await get_guild_settings(guild_id)
    pool = _require_pool()
    columns = list(kwargs.keys())
    set_clause = ", ".join(f"{col} = ${i+2}" for i, col in enumerate(columns))
    values = [kwargs[col] for col in columns]
    async with pool.acquire() as conn:
        await conn.execute(f"UPDATE guild_settings SET {set_clause} WHERE guild_id = $1", guild_id, *values)


async def clear_vent_channel(guild_id: int):
    await update_guild_setting(guild_id, vent_channel_id=None)


# ---------------------------------------------------------------------------
# Personality
# ---------------------------------------------------------------------------

async def get_personality(guild_id: int) -> dict:
    pool = _require_pool()
    async with pool.acquire() as conn:
        row = await conn.fetchrow("SELECT * FROM personality WHERE guild_id = $1", guild_id)
        if row is None:
            await conn.execute("INSERT INTO personality (guild_id) VALUES ($1) ON CONFLICT DO NOTHING", guild_id)
            row = await conn.fetchrow("SELECT * FROM personality WHERE guild_id = $1", guild_id)
        return dict(row)


VALID_PERSONALITY_FIELDS = {"name", "age", "pronouns", "role", "traits", "backstory", "speaking_style", "boundaries"}


async def set_personality_field(guild_id: int, field: str, value: str):
    if field not in VALID_PERSONALITY_FIELDS:
        raise ValueError(f"Unknown personality field: {field}")
    await get_personality(guild_id)
    pool = _require_pool()
    async with pool.acquire() as conn:
        await conn.execute(f"UPDATE personality SET {field} = $2 WHERE guild_id = $1", guild_id, value)


async def reset_personality(guild_id: int):
    pool = _require_pool()
    async with pool.acquire() as conn:
        await conn.execute("DELETE FROM personality WHERE guild_id = $1", guild_id)
    await get_personality(guild_id)


# ---------------------------------------------------------------------------
# Warnings
# ---------------------------------------------------------------------------

async def add_warning(guild_id: int, user_id: int, moderator_id: int, reason: str):
    pool = _require_pool()
    async with pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO warnings (guild_id, user_id, moderator_id, reason) VALUES ($1,$2,$3,$4)",
            guild_id, user_id, moderator_id, reason,
        )


async def get_warnings(guild_id: int, user_id: int) -> list[dict]:
    pool = _require_pool()
    async with pool.acquire() as conn:
        rows = await conn.fetch("SELECT * FROM warnings WHERE guild_id=$1 AND user_id=$2 ORDER BY created_at DESC", guild_id, user_id)
        return [dict(r) for r in rows]


async def clear_warnings(guild_id: int, user_id: int):
    pool = _require_pool()
    async with pool.acquire() as conn:
        await conn.execute("DELETE FROM warnings WHERE guild_id=$1 AND user_id=$2", guild_id, user_id)


# ---------------------------------------------------------------------------
# Chat memory
# ---------------------------------------------------------------------------

CHAT_MEMORY_KEEP = 30

async def add_chat_message(guild_id: int, channel_id: int, speaker_id: int | None,
                           speaker_name: str | None, role: str, content: str):
    pool = _require_pool()
    async with pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO chat_memory (guild_id, channel_id, speaker_id, speaker_name, role, content) VALUES ($1,$2,$3,$4,$5,$6)",
            guild_id, channel_id, speaker_id, speaker_name, role, content,
        )
        # prune old messages, keep newest CHAT_MEMORY_KEEP
        await conn.execute(
            """
            DELETE FROM chat_memory
            WHERE id IN (
                SELECT id FROM chat_memory
                WHERE guild_id=$1 AND channel_id=$2
                ORDER BY created_at DESC
                OFFSET $3
            )
            """,
            guild_id, channel_id, CHAT_MEMORY_KEEP,
        )


async def get_chat_history(guild_id: int, channel_id: int, limit: int = 24) -> list[dict]:
    pool = _require_pool()
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT * FROM (
                SELECT * FROM chat_memory
                WHERE guild_id=$1 AND channel_id=$2
                ORDER BY created_at DESC
                LIMIT $3
            ) t ORDER BY created_at ASC
            """,
            guild_id, channel_id, limit,
        )
        return [dict(r) for r in rows]


# ---------------------------------------------------------------------------
# User profiles / relationships
# ---------------------------------------------------------------------------

def relationship_tier(score: int) -> str:
    if score >= 400: return "best_friend"
    if score >= 150: return "close_friend"
    if score >= 50:  return "friend"
    return "member"

def relationship_label(score: int) -> str:
    tier = relationship_tier(score)
    return {"member":"member","friend":"friend","close_friend":"close friend","best_friend":"best friend"}[tier]


async def get_profile(guild_id: int, user_id: int) -> dict | None:
    pool = _require_pool()
    async with pool.acquire() as conn:
        row = await conn.fetchrow("SELECT * FROM user_profiles WHERE guild_id=$1 AND user_id=$2", guild_id, user_id)
        return dict(row) if row else None


async def touch_profile(guild_id: int, user_id: int, username: str, display_name: str) -> dict:
    pool = _require_pool()
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            """
            INSERT INTO user_profiles (guild_id, user_id, username, display_name, message_count, last_seen)
            VALUES ($1,$2,$3,$4,1,now())
            ON CONFLICT (guild_id, user_id) DO UPDATE
            SET username=$3, display_name=$4,
                message_count=user_profiles.message_count+1,
                last_seen=now()
            RETURNING *
            """,
            guild_id, user_id, username, display_name,
        )
        return dict(row)


async def set_user_preference(guild_id: int, user_id: int, *, preferred_language: str | None = None,
                              response_style: str | None = None):
    updates = {}
    if preferred_language is not None: updates["preferred_language"] = preferred_language
    if response_style is not None: updates["response_style"] = response_style
    if not updates: return
    pool = _require_pool()
    cols = list(updates.keys())
    set_clause = ", ".join(f"{c} = ${i+3}" for i, c in enumerate(cols))
    vals = [updates[c] for c in cols]
    async with pool.acquire() as conn:
        await conn.execute(f"UPDATE user_profiles SET {set_clause} WHERE guild_id=$1 AND user_id=$2", guild_id, user_id, *vals)


async def set_user_voice(guild_id: int, user_id: int, enabled: bool, voice_name: str | None = None):
    pool = _require_pool()
    async with pool.acquire() as conn:
        if voice_name:
            await conn.execute(
                "UPDATE user_profiles SET voice_enabled=$3, voice_name=$4 WHERE guild_id=$1 AND user_id=$2",
                guild_id, user_id, enabled, voice_name,
            )
        else:
            await conn.execute(
                "UPDATE user_profiles SET voice_enabled=$3 WHERE guild_id=$1 AND user_id=$2",
                guild_id, user_id, enabled,
            )


async def update_profile_notes(guild_id: int, user_id: int, notes: str):
    pool = _require_pool()
    async with pool.acquire() as conn:
        await conn.execute("UPDATE user_profiles SET notes=$3 WHERE guild_id=$1 AND user_id=$2", guild_id, user_id, notes)


async def adjust_relationship_score(guild_id: int, user_id: int, delta: int):
    pool = _require_pool()
    async with pool.acquire() as conn:
        await conn.execute(
            """
            UPDATE user_profiles
            SET relationship_score = GREATEST(0, relationship_score + $3)
            WHERE guild_id=$1 AND user_id=$2
            """,
            guild_id, user_id, delta,
        )


# ---------------------------------------------------------------------------
# Game stats
# ---------------------------------------------------------------------------

async def record_game_result(guild_id: int, user_id: int, game: str, result: str):
    col = {"win": "wins", "loss": "losses", "draw": "draws"}.get(result)
    if col is None: raise ValueError(result)
    pool = _require_pool()
    async with pool.acquire() as conn:
        await conn.execute(
            f"""
            INSERT INTO game_stats (guild_id, user_id, game, {col})
            VALUES ($1,$2,$3,1)
            ON CONFLICT (guild_id, user_id, game) DO UPDATE SET {col}=game_stats.{col}+1
            """,
            guild_id, user_id, game,
        )


async def get_game_stats(guild_id: int, user_id: int, game: str) -> dict:
    pool = _require_pool()
    async with pool.acquire() as conn:
        row = await conn.fetchrow("SELECT * FROM game_stats WHERE guild_id=$1 AND user_id=$2 AND game=$3", guild_id, user_id, game)
        return dict(row) if row else {"wins":0,"losses":0,"draws":0}


# ---------------------------------------------------------------------------
# Cross-channel
# ---------------------------------------------------------------------------

async def get_recent_messages_by_user(guild_id: int, user_id: int, limit: int = 10) -> list[dict]:
    pool = _require_pool()
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT * FROM chat_memory
            WHERE guild_id=$1 AND speaker_id=$2 AND role='user'
            ORDER BY created_at DESC LIMIT $3
            """,
            guild_id, user_id, limit,
        )
        return [dict(r) for r in reversed(rows)]


# ---------------------------------------------------------------------------
# Feedback
# ---------------------------------------------------------------------------

async def add_feedback(guild_id: int, user_id: int, channel_id: int, message_snippet: str, rating: str, note: str | None = None):
    pool = _require_pool()
    async with pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO feedback (guild_id,user_id,channel_id,message_snippet,rating,note) VALUES ($1,$2,$3,$4,$5,$6)",
            guild_id, user_id, channel_id, message_snippet, rating, note,
        )


async def get_recent_negative_feedback(guild_id: int, limit: int = 5) -> list[dict]:
    pool = _require_pool()
    async with pool.acquire() as conn:
        rows = await conn.fetch("SELECT * FROM feedback WHERE guild_id=$1 AND rating='down' ORDER BY created_at DESC LIMIT $2", guild_id, limit)
        return [dict(r) for r in rows]


async def get_feedback_summary(guild_id: int) -> dict:
    pool = _require_pool()
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT COUNT(*) FILTER (WHERE rating='up') AS up, COUNT(*) FILTER (WHERE rating='down') AS down FROM feedback WHERE guild_id=$1",
            guild_id,
        )
        return dict(row)


# ---------------------------------------------------------------------------
# Economy
# ---------------------------------------------------------------------------

async def get_balance(guild_id: int, user_id: int) -> int:
    pool = _require_pool()
    async with pool.acquire() as conn:
        row = await conn.fetchrow("SELECT balance FROM economy WHERE guild_id=$1 AND user_id=$2", guild_id, user_id)
        return row["balance"] if row else 0


async def adjust_balance(guild_id: int, user_id: int, delta: int) -> int:
    pool = _require_pool()
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            """
            INSERT INTO economy (guild_id,user_id,balance)
            VALUES ($1,$2,GREATEST($3,0))
            ON CONFLICT (guild_id,user_id) DO UPDATE
            SET balance = GREATEST(economy.balance + $3, 0)
            RETURNING balance
            """,
            guild_id, user_id, delta,
        )
        return row["balance"]


async def get_leaderboard(guild_id: int, limit: int = 10) -> list[dict]:
    pool = _require_pool()
    async with pool.acquire() as conn:
        rows = await conn.fetch("SELECT * FROM economy WHERE guild_id=$1 ORDER BY balance DESC LIMIT $2", guild_id, limit)
        return [dict(r) for r in rows]


# ---------------------------------------------------------------------------
# Member events / vent
# ---------------------------------------------------------------------------

async def set_vent_channel(guild_id: int, channel_id: int | None):
    await update_guild_setting(guild_id, vent_channel_id=channel_id)


async def record_member_event(guild_id: int, user_id: int, username: str, event_type: str, duration_seconds: int | None = None):
    pool = _require_pool()
    async with pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO member_events (guild_id,user_id,username,event_type,duration_seconds) VALUES ($1,$2,$3,$4,$5)",
            guild_id, user_id, username, event_type, duration_seconds,
        )


async def get_recent_member_events(guild_id: int, limit: int = 15) -> list[dict]:
    pool = _require_pool()
    async with pool.acquire() as conn:
        rows = await conn.fetch("SELECT * FROM member_events WHERE guild_id=$1 ORDER BY event_time DESC LIMIT $2", guild_id, limit)
        return [dict(r) for r in rows]

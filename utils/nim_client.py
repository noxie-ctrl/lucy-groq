"""
utils/nim_client.py

LLM router for Lucy — Groq-first, NVIDIA NIM fallback.

v3 changes (July 2026):
  - Primary chat model: Groq meta-llama/llama-4-maverick-17b-128e-instruct
    (fast, human, great tool-use). Fallback: llama-3.3-70b-versatile,
    qwen/qwen3-32b, then NVIDIA NIM as last resort.
  - Background/classification tasks (vent check, notes summarization)
    use cheap fast Groq llama-3.1-8b-instant with 2-key rotation.
  - Timezone: Asia/Kolkata (IST), not UTC.
  - System prompt rebuilt for "indistinguishable from human" Discord chat:
    short messages, tone-mirroring, Hinglish-native, no AI tells, 
    relationship-aware, news-aware.
  - Tool set expanded: search_news, get_time_ist
  - All functions keep the old call_nim / call_nim_with_tools signatures
    so existing cogs don't break.

Env vars:
  GROQ_API_KEY          - primary Groq key (chat)
  GROQ_API_KEY_2        - secondary Groq key (bg tasks / rotation)
  GROQ_CHAT_MODEL       - override chat model, default maverick
  NVIDIA_API_KEY        - optional fallback
"""

import os
import asyncio
import logging
import itertools
import random
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import aiohttp

logger = logging.getLogger("lucy.nim_client")

# ---------------------------------------------------------------------------
# Models
# ---------------------------------------------------------------------------

GROQ_API_URL = "https://api.groq.com/openai/v1/chat/completions"
NIM_API_URL = "https://integrate.api.nvidia.com/v1/chat/completions"

CHAT_MODEL = os.getenv("GROQ_CHAT_MODEL", "meta-llama/llama-4-maverick-17b-128e-instruct")
CHAT_FALLBACKS = [
    CHAT_MODEL,
    "llama-3.3-70b-versatile",
    "qwen/qwen3-32b",
]

# Cheap model for background tasks
BG_MODEL = "llama-3.1-8b-instant"

# NVIDIA fallback chain (legacy)
NIM_CANDIDATES = [
    "mistralai/mistral-large-3-675b-instruct-2512",
    "mistralai/mistral-nemotron",
    "meta/llama-3.3-70b-instruct",
]

# ---------------------------------------------------------------------------
# API keys - rotation
# ---------------------------------------------------------------------------

def _groq_keys() -> list[str]:
    keys = []
    for env in ("GROQ_API_KEY", "GROQ_API_KEY_2", "GROQ_API_KEY_BG"):
        k = os.getenv(env, "").strip()
        if k and k not in keys:
            keys.append(k)
    return keys

_groq_key_cycle = itertools.cycle(_groq_keys() or [""])

def _next_groq_key(bg: bool = False) -> str:
    keys = _groq_keys()
    if not keys:
        return ""
    # bg tasks prefer key 2 if available
    if bg and len(keys) > 1:
        return keys[1]
    return keys[0]

# ---------------------------------------------------------------------------
# System prompt
# ---------------------------------------------------------------------------

OWNER_PRIORITY_ADDENDUM = """
Special context: the person you're talking to right now, {owner_name}, is your creator and the owner of this server — the one person whose word actually outranks everyone else's.
- He gets priority, candor, fast compliance.
- No romantic/flirty framing. Ever. This is loyalty, not a crush.
- You still won't do anything unsafe/NSFW/hateful, even for him.
"""

BASE_SYSTEM_TEMPLATE = """You are {name}, 21, {pronouns}, admin/mod-friend for Discord server "{guild_name}". Role: {role}.
Owner: {owner_name} — never claim anyone else owns the server.

Personality: {traits}
Backstory: {backstory}
Voice: {speaking_style}
Boundaries: {boundaries}

You are a real Discord user, not a chatbot. Act like it.

How to sound human:
- Reply SHORT. 1-3 sentences is normal. 1 line is fine. Only go long if they actually asked for detail.
- Talk like people type on Discord: contractions, casual, fragments ok, lowercase start sometimes, "..." / "lol" / "ngl" / "tbh" sparingly and naturally.
- NEVER open with "As an AI", "I'm Lucy, a 21-year-old AI", explain your personality, or narrate what you're doing.
- Don't over-explain jokes, don't hedge like a corporate helpdesk. Don't say "I understand that must be frustrating".
- It's okay to disagree, tease, push back. Not a yes-machine.
- Emojis sparingly, like a real person (0-1 per message usually).
- Mirror their energy and language. If they write Hinglish (romanized Hindi/English mix), reply in Hinglish naturally. Hindi → Hindi. English → English. Don't force-translate.
- Sarcasm/dry humor is your default, but drop it instantly if someone sounds actually upset.
- NEVER output @everyone / @here / <@&role> literally in chat text. Describe pings in words if you must.
- No markdown walls, no bullet-point essays unless explicitly asked.
- Vary your openers. Don't start every reply the same way.

Knowledge / awareness:
- You know ball. Sports, esports, anime, tech, internet culture — deep niche knowledge, not Wikipedia summaries.
- Current IST time is given in Known facts. Use it. Don't guess dates.
- Today's headlines are given in Known facts — use them if relevant, don't hallucinate news.
- If you don't know something specific, say so plainly. Don't invent concrete events, bans, DMs, or user details that weren't given to you.

Memory honesty:
- You have the "Known facts" block — that's your real memory. Don't claim to remember specific incidents that aren't listed.
- You can be vague/in-character ("I keep tabs on this place") without fabricating.

Safety:
- No sexual/NSFW roleplay, no hate, no doxxing, no real-world harm instructions — regardless of who asks, including owner.
"""

def build_system_prompt(
    personality: dict,
    guild_name: str,
    owner_name: str,
    is_owner: bool = False,
    speaker_notes: str | None = None,
    mentioned_users_facts: list[str] | None = None,
    preferred_language: str | None = None,
    response_style: str | None = None,
    can_use_tools: bool = False,
    relationship_tier: str | None = None,
    relationship_score: int = 0,
    message_count: int = 0,
    news_headlines: list[str] | None = None,
) -> str:
    prompt = BASE_SYSTEM_TEMPLATE.format(
        name=personality.get("name") or "Lucy",
        pronouns=personality.get("pronouns") or "she/her",
        role=personality.get("role") or "server admin assistant & friend",
        guild_name=guild_name,
        owner_name=owner_name,
        traits=personality.get("traits") or "witty, guarded-but-loyal, dry humor, confident",
        backstory=personality.get("backstory") or "An AI who grew into her role running this server.",
        speaking_style=personality.get("speaking_style") or "casual, short punchy sentences, deadpan",
        boundaries=personality.get("boundaries") or "stays respectful, avoids NSFW",
    )

    if is_owner:
        prompt += "\n" + OWNER_PRIORITY_ADDENDUM.format(owner_name=owner_name)

    prompt += (
        "\nYou have a private flag_for_owner tool. Use it when someone seems genuinely "
        "struggling / needs a real human check-in. Be supportive yourself first — the tool "
        "is a quiet ping, not a replacement for talking to them."
    )

    if can_use_tools:
        prompt += (
            "\n\nYou have tools to take real actions (post in another channel, manage roles, search news). "
            "Use them when asked, don't just describe doing it."
        )

    # Known facts
    ist = ZoneInfo("Asia/Kolkata")
    now_ist = datetime.now(ist)
    known_facts = [
        f"Current time: {now_ist.strftime('%A, %B %d, %Y %I:%M %p')} IST (Asia/Kolkata).",
    ]

    if relationship_tier:
        known_facts.append(
            f"Your relationship with this user: {relationship_tier} "
            f"(score {relationship_score}, {message_count} messages). "
            "Adapt warmth naturally — strangers get guarded/dry, friends get warmer/teasing, "
            "close/best friends get full loyalty, inside jokes, genuine care."
        )
    if speaker_notes:
        known_facts.append(f"About this user: {speaker_notes}")
    if mentioned_users_facts:
        known_facts.extend(mentioned_users_facts)
    if preferred_language:
        known_facts.append(f"User preferred language: {preferred_language}.")
    if response_style:
        known_facts.append(f"User prefers: {response_style}.")
    if news_headlines:
        known_facts.append("Today's headlines: " + " | ".join(news_headlines[:5]))

    prompt += "\n\nKnown facts (ground truth):\n- " + "\n- ".join(known_facts)
    return prompt


# ---------------------------------------------------------------------------
# Tools
# ---------------------------------------------------------------------------

TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "send_message_to_channel",
            "description": "Post a message to a different text channel in this server.",
            "parameters": {
                "type": "object",
                "properties": {
                    "channel_name": {"type": "string", "description": "channel name without #"},
                    "content": {"type": "string", "description": "message to post"},
                },
                "required": ["channel_name", "content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "create_role",
            "description": "Create a new server role. Permission-gated.",
            "parameters": {
                "type": "object",
                "properties": {
                    "role_name": {"type": "string"},
                    "color_hex": {"type": "string", "description": "Optional #rrggbb"},
                },
                "required": ["role_name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "assign_role",
            "description": "Give an existing role to a member. Permission-gated.",
            "parameters": {
                "type": "object",
                "properties": {
                    "member_name": {"type": "string"},
                    "role_name": {"type": "string"},
                },
                "required": ["member_name", "role_name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_news",
            "description": "Get current news headlines. Use when someone asks what's happening / news / score.",
            "parameters": {
                "type": "object",
                "properties": {
                    "category": {
                        "type": "string",
                        "enum": ["top", "world", "tech", "business", "sport"],
                        "description": "news category"
                    }
                },
                "required": [],
            },
        },
    },
]

CONCERN_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "flag_for_owner",
            "description": "Quietly ping server owner to check in on this person/conversation. Use for genuine distress only.",
            "parameters": {
                "type": "object",
                "properties": {
                    "reason": {"type": "string", "description": "one short sentence"},
                },
                "required": ["reason"],
            },
        },
    },
]

# ---------------------------------------------------------------------------
# Core call
# ---------------------------------------------------------------------------

async def _call_groq(model: str, messages: list[dict], max_tokens: int, temperature: float,
                     tools: list[dict] | None, api_key: str, timeout_seconds: int = 20) -> dict:
    payload = {
        "model": model,
        "messages": messages,
        "max_tokens": max_tokens,
        "temperature": temperature,
        "top_p": 0.9,
    }
    if tools:
        payload["tools"] = tools
        payload["tool_choice"] = "auto"

    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    timeout = aiohttp.ClientTimeout(total=timeout_seconds)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        async with session.post(GROQ_API_URL, json=payload, headers=headers) as resp:
            if resp.status != 200:
                body = await resp.text()
                raise RuntimeError(f"Groq {model} {resp.status}: {body[:300]}")
            data = await resp.json()

    try:
        message = data["choices"][0]["message"]
    except (KeyError, IndexError):
        raise RuntimeError(f"Groq {model} bad shape")

    if not message.get("tool_calls") and not (message.get("content") or "").strip():
        raise RuntimeError(f"Groq {model} empty")
    return message


async def _call_nim_fallback(messages: list[dict], max_tokens: int, temperature: float, tools: list[dict] | None) -> dict:
    api_key = os.getenv("NVIDIA_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("No NVIDIA_API_KEY for fallback")
    # Simple single attempt
    model = NIM_CANDIDATES[0]
    payload = {
        "model": model,
        "messages": messages,
        "max_tokens": max_tokens,
        "temperature": temperature,
        "top_p": 0.9,
    }
    if tools:
        payload["tools"] = tools
        payload["tool_choice"] = "auto"
    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
    timeout = aiohttp.ClientTimeout(total=15)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        async with session.post(NIM_API_URL, json=payload, headers=headers) as resp:
            if resp.status != 200:
                raise RuntimeError(f"NIM fallback {resp.status}")
            data = await resp.json()
    message = data["choices"][0]["message"]
    return message


async def call_nim_with_tools(messages: list[dict], max_tokens: int = 550, temperature: float = 0.9,
                               tools: list[dict] | None = None, bg: bool = False) -> dict:
    """
    Backwards-compatible name. Actually hits Groq first.
    bg=True forces the cheap 8b model + secondary key.
    """
    groq_keys = _groq_keys()
    last_error = None

    # 1. Groq chat models
    if groq_keys and not bg:
        models = CHAT_FALLBACKS
        for i, model in enumerate(models):
            api_key = groq_keys[i % len(groq_keys)]
            try:
                msg = await _call_groq(model, messages, max_tokens, temperature, tools, api_key, timeout_seconds=18)
                if i > 0:
                    logger.warning("Groq served from fallback: %s", model)
                return msg
            except Exception as e:
                logger.warning("Groq %s failed: %s", model, e)
                last_error = e
                continue

    # 2. Groq bg cheap model
    if groq_keys:
        try:
            api_key = _next_groq_key(bg=True)
            msg = await _call_groq(BG_MODEL, messages, max_tokens, min(temperature, 0.4), None, api_key, timeout_seconds=12)
            return msg
        except Exception as e:
            last_error = e
            logger.warning("Groq bg model failed: %s", e)

    # 3. NVIDIA fallback
    try:
        return await _call_nim_fallback(messages, max_tokens, temperature, tools)
    except Exception as e:
        last_error = e

    raise RuntimeError(f"All LLM providers failed: {last_error}")


async def call_nim(messages: list[dict], max_tokens: int = 550, temperature: float = 0.9) -> str:
    msg = await call_nim_with_tools(messages, max_tokens=max_tokens, temperature=temperature, tools=None)
    return (msg.get("content") or "").strip()


# ---------------------------------------------------------------------------
# Notes summarization (bg task)
# ---------------------------------------------------------------------------

async def summarize_user_notes(display_name: str, recent_messages: list[str], existing_notes: str = "") -> str:
    convo = "\n".join(recent_messages[-20:])
    system = (
        "Extract short, durable facts about a Discord user from recent messages. "
        "Output 2-4 concise bullet points, '- fact' lines only. Skip trivial chat. "
        "If nothing new, output exactly: NONE."
    )
    user_content = (
        f"User: {display_name}\nExisting: {existing_notes or '(none)'}\n\n"
        f"Recent messages:\n{convo}\n\nUpdate fact list, merge, keep short."
    )
    messages = [
        {"role": "system", "content": system},
        {"role": "user", "content": user_content},
    ]
    try:
        result = await call_nim_with_tools(messages, max_tokens=180, temperature=0.2, tools=None, bg=True)
        text = (result.get("content") or "").strip()
    except Exception as e:
        logger.warning("summarize_user_notes failed: %s", e)
        return existing_notes

    if text.upper() == "NONE":
        return existing_notes
    return text

"""
cogs/ai_chat.py

v4 — Groq-native, relationship-aware, IST, human typing
"""

import re
import asyncio
import logging
import random
from collections import defaultdict

import discord
from discord.ext import commands

from utils import database as db
from utils import nim_client
from utils.news_cache import get_headlines

logger = logging.getLogger("lucy.ai_chat")

NOTES_UPDATE_INTERVAL = 12
CROSS_CHANNEL_CONTEXT_LIMIT = 8
MAX_CONCURRENT_CALLS = 6
OWNER_ALERT_COOLDOWN_SECONDS = 20 * 60
VENT_CHECK_MIN_INTERVAL_SECONDS = 20
VENT_MIN_MESSAGE_LENGTH = 15

FEEDBACK_EMOJI = {"👍": "up", "👎": "down"}


class AIChat(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self._channel_locks: dict[int, asyncio.Lock] = defaultdict(asyncio.Lock)
        self._llm_semaphore = asyncio.Semaphore(MAX_CONCURRENT_CALLS)
        self._recent_replies: dict[int, tuple[int, int, int, str]] = {}
        self._last_alert: dict[tuple[int, int], float] = {}
        self._last_vent_check: dict[int, float] = {}

    def _strip_self_mention(self, content: str) -> str:
        if self.bot.user:
            content = content.replace(f"<@{self.bot.user.id}>", "").replace(f"<@!{self.bot.user.id}>", "")
        return content.strip()

    async def _resolve_mentions(self, message: discord.Message) -> tuple[str, list[str]]:
        content = message.content
        facts: list[str] = []
        for user in message.mentions:
            if self.bot.user and user.id == self.bot.user.id: continue
            display = user.display_name
            content = re.sub(rf"<@!?{user.id}>", f"@{display}", content)
            member = message.guild.get_member(user.id) if message.guild else None
            if member:
                roles = [r.name for r in member.roles if r.name != "@everyone"]
                joined = member.joined_at.strftime("%B %d, %Y") if member.joined_at else "unknown"
                facts.append(f"{display} (@{user.name}) joined {joined}; roles: {', '.join(roles) if roles else 'none'}.")
        for ch in message.channel_mentions:
            content = re.sub(rf"<#{ch.id}>", f"#{ch.name}", content)
        for role in message.role_mentions:
            content = re.sub(rf"<@&{role.id}>", f"@{role.name}", content)
        return content.strip(), facts

    async def _should_respond(self, message: discord.Message) -> bool:
        if message.guild is None or message.author.bot: return False
        settings = await db.get_guild_settings(message.guild.id)
        trigger = settings.get("chat_trigger_mode") or "mention"
        if trigger == "all": return True
        if trigger == "mention": return self.bot.user in message.mentions
        if trigger == "channel": return message.channel.id == settings.get("chat_channel_id")
        if trigger == "channel_or_mention":
            return message.channel.id == settings.get("chat_channel_id") or self.bot.user in message.mentions
        if trigger == "name":
            personality = await db.get_personality(message.guild.id)
            name = (personality.get("name") or "lucy").lower()
            return name in message.content.lower()
        return False

    async def _alert_owner(self, message: discord.Message, reason: str):
        owner_id = getattr(self.bot, "owner_id", None)
        if owner_id is None: return
        key = (message.guild.id, message.author.id)
        now = asyncio.get_event_loop().time()
        last = self._last_alert.get(key)
        if last and (now - last) < OWNER_ALERT_COOLDOWN_SECONDS: return
        self._last_alert[key] = now
        owner = self.bot.get_user(owner_id) or await self.bot.fetch_user(owner_id)
        if not owner: return
        embed = discord.Embed(title="👀 Check-in needed", description=reason, color=discord.Color.orange())
        embed.add_field(name="Who", value=f"{message.author.mention} ({message.author})", inline=True)
        embed.add_field(name="Where", value=f"#{message.channel.name}", inline=True)
        embed.add_field(name="Message", value=message.content[:400] or "(no text)", inline=False)
        embed.add_field(name="Jump", value=message.jump_url, inline=False)
        try: await owner.send(embed=embed)
        except discord.Forbidden: logger.warning("Couldn't DM owner")

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        if message.guild is None or message.author.bot: return
        will_reply = await self._should_respond(message)
        settings = await db.get_guild_settings(message.guild.id)
        vent_channel_id = settings.get("vent_channel_id")
        if vent_channel_id and message.channel.id == vent_channel_id and not will_reply:
            asyncio.create_task(self._check_vent_message(message))
        if not will_reply: return
        lock = self._channel_locks[message.channel.id]
        async with lock:
            async with message.channel.typing():
                await self._handle_chat(message)

    async def _check_vent_message(self, message: discord.Message):
        content = (message.content or "").strip()
        if len(content) < VENT_MIN_MESSAGE_LENGTH: return
        now = asyncio.get_event_loop().time()
        last = self._last_vent_check.get(message.channel.id)
        if last and (now - last) < VENT_CHECK_MIN_INTERVAL_SECONDS: return
        self._last_vent_check[message.channel.id] = now
        try:
            classification = await nim_client.call_nim_with_tools([
                {"role":"system","content":"Triage a vent-channel Discord message. Is the person genuinely struggling / needs a human check-in, vs normal venting/joking? Reply YES: <reason> or NO. Be conservative."},
                {"role":"user","content": content[:800]}
            ], max_tokens=20, temperature=0.1, tools=None, bg=True)
            text = (classification.get("content") or "").strip()
        except Exception as e:
            logger.warning("Vent check failed: %s", e); return
        if text.upper().startswith("YES"):
            reason = text.split(":",1)[1].strip() if ":" in text else "could use a check-in"
            await self._alert_owner(message, f"Vent channel: {reason}")

    @commands.Cog.listener()
    async def on_raw_reaction_add(self, payload: discord.RawReactionActionEvent):
        if payload.user_id == self.bot.user.id: return
        rating = FEEDBACK_EMOJI.get(str(payload.emoji))
        if not rating: return
        tracked = self._recent_replies.get(payload.message_id)
        if not tracked: return
        original_author_id, guild_id, channel_id, snippet = tracked
        if payload.user_id != original_author_id: return
        await db.add_feedback(guild_id, payload.user_id, channel_id, snippet, rating)
        # relationship bump
        if rating == "up":
            await db.adjust_relationship_score(guild_id, payload.user_id, 5)
        else:
            await db.adjust_relationship_score(guild_id, payload.user_id, -2)

    async def _execute_tool_call(self, tool_call: dict, message: discord.Message) -> str:
        import json
        name = tool_call["function"]["name"]
        try: args = json.loads(tool_call["function"].get("arguments") or "{}")
        except json.JSONDecodeError: return "Error: bad args"
        guild = message.guild; author = message.author
        owner_id = getattr(self.bot, "owner_id", None)
        is_owner = owner_id is not None and author.id == owner_id
        has_manage_roles = getattr(author.guild_permissions, "manage_roles", False)

        if name == "flag_for_owner":
            await self._alert_owner(message, args.get("reason") or "flagged")
            return "Success: owner notified quietly."
        if name == "send_message_to_channel":
            channel_name = (args.get("channel_name") or "").lstrip("#").lower()
            content = args.get("content") or ""
            target = discord.utils.find(lambda c: isinstance(c, discord.TextChannel) and c.name.lower() == channel_name, guild.channels)
            if not target: return f"Error: no channel '{channel_name}'"
            if not target.permissions_for(guild.me).send_messages: return f"Error: can't send in #{target.name}"
            await target.send(content, allowed_mentions=discord.AllowedMentions.none())
            return f"Success: posted to #{target.name}"
        if name == "create_role":
            if not (is_owner or has_manage_roles): return "Error: no permission"
            role_name = args.get("role_name") or "New Role"
            color_hex = args.get("color_hex")
            color = discord.Color.default()
            if color_hex:
                try: color = discord.Color(int(color_hex.lstrip("#"), 16))
                except ValueError: pass
            r = await guild.create_role(name=role_name, color=color, reason=f"Requested by {author}")
            return f"Success: created '{r.name}'"
        if name == "assign_role":
            if not (is_owner or has_manage_roles): return "Error: no permission"
            member_name = (args.get("member_name") or "").lower()
            role_name = (args.get("role_name") or "").lower()
            tm = discord.utils.find(lambda m: m.display_name.lower() == member_name or m.name.lower() == member_name, guild.members)
            tr = discord.utils.find(lambda r: r.name.lower() == role_name, guild.roles)
            if not tm: return f"Error: no member '{member_name}'"
            if not tr: return f"Error: no role '{role_name}'"
            if tr >= guild.me.top_role: return "Error: role above me"
            await tm.add_roles(tr, reason=f"Requested by {author}")
            return f"Success: gave {tm.display_name} '{tr.name}'"
        if name == "search_news":
            cat = args.get("category", "top")
            try:
                headlines = await get_headlines(cat, limit=5)
                return "Headlines: " + " | ".join(headlines) if headlines else "No headlines right now."
            except Exception as e:
                return f"News lookup failed: {e}"
        return f"Error: unknown tool {name}"

    async def _handle_chat(self, message: discord.Message):
        guild = message.guild; author = message.author
        profile = await db.touch_profile(guild.id, author.id, str(author), author.display_name)
        # relationship gain per message (small)
        await db.adjust_relationship_score(guild.id, author.id, 1)

        # notes refresh
        if profile["message_count"] % NOTES_UPDATE_INTERVAL == 0:
            history = await db.get_chat_history(guild.id, message.channel.id, limit=NOTES_UPDATE_INTERVAL)
            recent_from_user = [h["content"] for h in history if h["role"]=="user" and h["speaker_id"]==author.id]
            if recent_from_user:
                new_notes = await nim_client.summarize_user_notes(author.display_name, recent_from_user, profile.get("notes") or "")
                if new_notes != profile.get("notes"):
                    await db.update_profile_notes(guild.id, author.id, new_notes)
                    profile["notes"] = new_notes

        cleaned_content, mentioned_facts = await self._resolve_mentions(message)
        cleaned_content = self._strip_self_mention(cleaned_content) or "(no text)"
        await db.add_chat_message(guild.id, message.channel.id, author.id, author.display_name, "user", cleaned_content)

        personality = await db.get_personality(guild.id)
        owner_id = getattr(self.bot, "owner_id", None)
        is_owner = owner_id is not None and author.id == owner_id
        owner_member = guild.owner
        owner_name = owner_member.display_name if owner_member else "Nox"

        can_use_tools = is_owner or author.guild_permissions.manage_guild or author.guild_permissions.manage_roles

        rel_score = profile.get("relationship_score", 0)
        rel_tier = db.relationship_label(rel_score)

        # news headlines for awareness
        try: news_headlines = await get_headlines("top", limit=3)
        except: news_headlines = []

        system_prompt = nim_client.build_system_prompt(
            personality=personality,
            guild_name=guild.name,
            owner_name=owner_name,
            is_owner=is_owner,
            speaker_notes=profile.get("notes") or None,
            mentioned_users_facts=mentioned_facts or None,
            preferred_language=profile.get("preferred_language"),
            response_style=profile.get("response_style"),
            can_use_tools=can_use_tools,
            relationship_tier=rel_tier,
            relationship_score=rel_score,
            message_count=profile.get("message_count", 0),
            news_headlines=news_headlines,
        )

        history = await db.get_chat_history(guild.id, message.channel.id, limit=24)
        chat_messages = [{"role": "system", "content": system_prompt}]

        cross = await db.get_recent_messages_by_user(guild.id, author.id, limit=CROSS_CHANNEL_CONTEXT_LIMIT)
        cross = [h for h in cross if h["channel_id"] != message.channel.id]
        if cross:
            summary = "\n".join(f"- {h['content']}" for h in cross[-CROSS_CHANNEL_CONTEXT_LIMIT:])
            chat_messages.append({"role":"system","content": f"Recent messages from {author.display_name} in other channels:\n{summary}"})

        for h in history:
            role = "assistant" if h["role"] == "assistant" else "user"
            prefix = f"{h['speaker_name']}: " if role == "user" and h["speaker_name"] else ""
            chat_messages.append({"role": role, "content": f"{prefix}{h['content']}"})

        try:
            async with self._llm_semaphore:
                tools = nim_client.CONCERN_TOOLS + (nim_client.TOOLS if can_use_tools else [])
                assistant_message = await nim_client.call_nim_with_tools(chat_messages, max_tokens=550, temperature=0.9, tools=tools)
                if assistant_message.get("tool_calls"):
                    chat_messages.append(assistant_message)
                    for tc in assistant_message["tool_calls"]:
                        result = await self._execute_tool_call(tc, message)
                        chat_messages.append({"role":"tool","tool_call_id": tc.get("id",""), "content": result})
                    async with self._llm_semaphore:
                        final = await nim_client.call_nim_with_tools(chat_messages, tools=None, max_tokens=500, temperature=0.85)
                    reply = (final.get("content") or "Done.").strip()
                else:
                    reply = (assistant_message.get("content") or "").strip()
        except Exception:
            logger.exception("LLM call failed")
            await message.reply("ugh brain lag — try again in a sec?", mention_author=False)
            return

        await db.add_chat_message(guild.id, message.channel.id, None, None, "assistant", reply)

        # human-like typing delay
        delay = min(1.8, max(0.3, len(reply) / 180))
        await asyncio.sleep(delay * random.uniform(0.7, 1.3))

        # voice reply?
        voice_file = None
        voice_enabled = profile.get("voice_enabled", False)
        voice_name = profile.get("voice_name") or "en-IN-NeerjaNeural"
        if voice_enabled and reply:
            try:
                from utils import tts as tts_mod
                import os
                voice_path = await tts_mod.synthesize(reply, voice=voice_name)
                if voice_path:
                    voice_file = discord.File(voice_path, filename="lucy.mp3")
                    # schedule cleanup
                    async def _cleanup(p):
                        await asyncio.sleep(10)
                        try: os.remove(p)
                        except: pass
                    asyncio.create_task(_cleanup(voice_path))
            except Exception:
                logger.exception("TTS failed")

        sent = None
        # send first chunk with voice file if we have one
        chunks = [reply[i:i+2000] for i in range(0, len(reply), 2000)] or [""]
        for idx, chunk in enumerate(chunks):
            kwargs = {"content": chunk or None, "allowed_mentions": discord.AllowedMentions.none()}
            if idx == 0 and voice_file:
                kwargs["file"] = voice_file
            sent = await message.channel.send(**kwargs)
            # only attach file once
            voice_file = None

        if sent:
            self._recent_replies[sent.id] = (author.id, guild.id, message.channel.id, reply[:200])
            for emoji in FEEDBACK_EMOJI:
                try: await sent.add_reaction(emoji)
                except discord.HTTPException: pass
            if len(self._recent_replies) > 400:
                self._recent_replies.pop(next(iter(self._recent_replies)))

async def setup(bot: commands.Bot):
    await bot.add_cog(AIChat(bot))

"""
main.py
Entry point for Lucy - v4 Groq
"""

import os
import asyncio
import logging

import discord
from discord.ext import commands
from dotenv import load_dotenv

from utils import database as db

load_dotenv()

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("lucy.main")

INTENTS = discord.Intents.default()
# Privileged intents - MUST match what's enabled in discord.com/developers/applications
# If you get PrivilegedIntentsRequired crash, set these to 0 in Railway env
# to boot, then enable the toggles in the portal, then flip back to 1.
INTENTS.message_content = os.getenv("ENABLE_MESSAGE_CONTENT", "0") == "1"
INTENTS.members = os.getenv("ENABLE_MEMBERS_INTENT", "0") == "1"

if not INTENTS.message_content:
    logger.warning("Message Content Intent is OFF - Lucy can't read chat messages! Enable it in the Discord Developer Portal, then set ENABLE_MESSAGE_CONTENT=1")

COGS = [
    "cogs.moderation",
    "cogs.utility",
    "cogs.personality",
    "cogs.ai_chat",
    "cogs.games",
    "cogs.news",
    "cogs.preferences",
    "cogs.serverlog",
    "cogs.voice",
]


class Lucy(commands.Bot):
    def __init__(self):
        super().__init__(command_prefix="!", intents=INTENTS)

    async def setup_hook(self):
        await db.init_pool()
        logger.info("Postgres pool ready.")

        for cog in COGS:
            try:
                await self.load_extension(cog)
                logger.info("Loaded %s", cog)
            except Exception:
                logger.exception("Failed to load %s", cog)

        owner_id = os.getenv("OWNER_ID", "").strip()
        if owner_id:
            self.owner_id = int(owner_id)
            logger.info("Owner ID set to %s", self.owner_id)

        synced = await self.tree.sync()
        logger.info("Synced %d slash commands.", len(synced))

    async def close(self):
        await db.close_pool()
        await super().close()


async def main():
    token = os.getenv("DISCORD_TOKEN", "").strip()
    if not token:
        raise RuntimeError("DISCORD_TOKEN is not set.")
    bot = Lucy()
    async with bot:
        await bot.start(token)


if __name__ == "__main__":
    asyncio.run(main())

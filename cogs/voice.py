import discord
from discord import app_commands
from discord.ext import commands
from utils import database as db

VOICE_CHOICES = [
    app_commands.Choice(name="Neerja (India, female - default)", value="en-IN-NeerjaNeural"),
    app_commands.Choice(name="Jenny (US, female)", value="en-US-JennyNeural"),
    app_commands.Choice(name="Aria (US, female)", value="en-US-AriaNeural"),
    app_commands.Choice(name="Guy (US, male)", value="en-US-GuyNeural"),
    app_commands.Choice(name="Prabhat (India, male)", value="en-IN-PrabhatNeural"),
]

class Voice(commands.Cog):
    def __init__(self, bot): self.bot = bot

    @app_commands.command(name="voice", description="Turn Lucy's voice replies on/off")
    @app_commands.describe(enabled="Send voice messages with text replies?")
    async def voice_toggle(self, interaction: discord.Interaction, enabled: bool):
        await db.touch_profile(interaction.guild_id, interaction.user.id, str(interaction.user), interaction.user.display_name)
        await db.set_user_voice(interaction.guild_id, interaction.user.id, enabled)
        await interaction.response.send_message(
            f"🎙️ Voice replies {'enabled' if enabled else 'disabled'} for you.",
            ephemeral=True
        )

    @app_commands.command(name="voiceset", description="Choose Lucy's voice for your replies")
    @app_commands.describe(voice="Which TTS voice to use")
    @app_commands.choices(voice=VOICE_CHOICES)
    async def voice_set(self, interaction: discord.Interaction, voice: app_commands.Choice[str]):
        await db.touch_profile(interaction.guild_id, interaction.user.id, str(interaction.user), interaction.user.display_name)
        await db.set_user_voice(interaction.guild_id, interaction.user.id, True, voice.value)
        await interaction.response.send_message(f"Voice set to **{voice.name}** and enabled.", ephemeral=True)

async def setup(bot): await bot.add_cog(Voice(bot))

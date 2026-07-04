# Lucy — NERV-HQ AI (Groq-powered)

Discord bot for server NERV-HQ. Persona: 21, sharp/guarded-until-trusted, dry-deadpan, Cyberpunk: Edgerunners Lucy-vibe (style only). Owner: Nox (`1462759265864519722`).

**v4 – July 2026**
- Chat LLM: Groq `meta-llama/llama-4-maverick-17b-128e-instruct` (fast, human). Fallbacks: `llama-3.3-70b-versatile`, `qwen3-32b`, then NVIDIA NIM.
- Background tasks (vent check, notes summarization) use `llama-3.1-8b-instant` with `GROQ_API_KEY_2` rotation.
- Indistinguishable Discord chat: short messages, tone-mirroring, Hinglish-native, IST time, no AI tells.
- Relationship system: member → friend (50) → close friend (150) → best friend (400). Score increases per message, +5 on 👍, game wins, etc. Injected into prompt so Lucy warms up naturally.
- Peak awareness: IST (Asia/Kolkata), live BBC news headlines injected into every prompt, `search_news` tool for on-demand lookups.
- Vent channel: passive watcher, throttled, flags owner via DM when genuine distress detected. `/setventchannel` / `/disableventchannel`.
- Games (all coin-linked): tictactoe, rps, guessnumber, trivia (OpenTDB), blackjack, connect4, coinflip, 8ball, wordle.
- Fixed: chat_memory pruning/history ordering (was inverted), timezone UTC→IST, relationship_score never updating, missing disablevent.
- Economy: shared coins, `/balance`, `/leaderboard`, `/gamestats`.

## Deploy – Railway
Env vars:
```
DISCORD_TOKEN=...
OWNER_ID=1462759265864519722
DATABASE_URL=${{Postgres.DATABASE_URL}}
GROQ_API_KEY=gsk_...
GROQ_API_KEY_2=gsk_...   # bg tasks
NVIDIA_API_KEY=...       # optional fallback
```
Worker: `python main.py`

Slash commands auto-sync on startup.

## Key slash commands
Chat: `/setchattrigger`, `/setchatchannel`, `/setventchannel`, `/disableventchannel`
Profile: `/mysettings`, `/myprofile`, `/feedbackstats`
Games: `/tictactoe`, `/rps`, `/guessnumber`, `/trivia`, `/blackjack`, `/connect4`, `/coinflip`, `/8ball`, `/wordle`, `/balance`, `/leaderboard`, `/gamestats`
Mod: `/ban /kick /mute /warn /warnings /purge`
Util: `/serverinfo`, `/userinfo`, `/ticket`, `/news`

Postgres schema auto-migrates on boot.
# lucy-groq

"""
cogs/games.py
v3 — Lucy Games Arcade
- tictactoe, rps, guessnumber (legacy, kept)
- NEW: trivia, blackjack, connect4, coinflip, 8ball, wordle
All feed shared economy.
"""

import random
import asyncio
import html
import aiohttp
import discord
from discord import app_commands
from discord.ext import commands
from utils import database as db

PAYOUT = {
    "tictactoe_win": 15, "tictactoe_draw": 5,
    "rps_win": 10, "rps_draw": 3,
    "guessnumber_solo_win": 15, "guessnumber_vs_player_win": 25, "guessnumber_vs_ai_win": 20,
    "trivia_win": 12,
    "blackjack_win": 25, "blackjack_draw": 8,
    "connect4_win": 20, "connect4_draw": 5,
    "coinflip_win": 8,
    "wordle_win": 30,
}

# ---------------------------------------------------------------------------
# TicTacToe (unchanged, compact)
# ---------------------------------------------------------------------------

class TicTacToeButton(discord.ui.Button):
    def __init__(self, x, y): super().__init__(style=discord.ButtonStyle.secondary, label="\u200b", row=y); self.x=x; self.y=y
    async def callback(self, interaction): await self.view.handle_move(interaction, self)

class TicTacToeView(discord.ui.View):
    def __init__(self, px, po, gid):
        super().__init__(timeout=180); self.px=px; self.po=po; self.gid=gid; self.cur=px
        self.board=[[None]*3 for _ in range(3)]
        for y in range(3):
            for x in range(3): self.add_item(TicTacToeButton(x,y))
    def _sym(self,p): return "X" if p.id==self.px.id else "O"
    def _winner(self):
        b=self.board
        lines=b+[[b[r][c] for r in range(3)] for c in range(3)]+[[b[i][i] for i in range(3)], [b[i][2-i] for i in range(3)]]
        for L in lines:
            if L[0] and L[0]==L[1]==L[2]: return L[0]
        if all(cell for row in b for cell in row): return "draw"
        return None
    async def handle_move(self, interaction, btn):
        if interaction.user.id != self.cur.id:
            await interaction.response.send_message("not your turn", ephemeral=True); return
        if self.board[btn.y][btn.x]: await interaction.response.send_message("taken", ephemeral=True); return
        s=self._sym(self.cur); self.board[btn.y][btn.x]=s; btn.label=s; btn.disabled=True
        btn.style = discord.ButtonStyle.danger if s=="X" else discord.ButtonStyle.primary
        r=self._winner()
        if not r:
            self.cur = self.po if self.cur==self.px else self.px
            await interaction.response.edit_message(content=f"{self.cur.mention}'s turn ({self._sym(self.cur)})", view=self); return
        for c in self.children: c.disabled=True
        if r=="draw":
            await db.record_game_result(self.gid, self.px.id, "tictactoe","draw"); await db.record_game_result(self.gid, self.po.id, "tictactoe","draw")
            await db.adjust_balance(self.gid, self.px.id, PAYOUT["tictactoe_draw"]); await db.adjust_balance(self.gid, self.po.id, PAYOUT["tictactoe_draw"])
            content=f"Draw! +{PAYOUT['tictactoe_draw']} each"
        else:
            winner=self.px if r=="X" else self.po; loser=self.po if winner==self.px else self.px
            await db.record_game_result(self.gid, winner.id, "tictactoe","win"); await db.record_game_result(self.gid, loser.id, "tictactoe","loss")
            bal=await db.adjust_balance(self.gid, winner.id, PAYOUT["tictactoe_win"])
            content=f"🎉 {winner.mention} wins! +{PAYOUT['tictactoe_win']} (bal {bal})"
        await interaction.response.edit_message(content=content, view=self); self.stop()

# ---------------------------------------------------------------------------
# RPS
# ---------------------------------------------------------------------------

class RPSView(discord.ui.View):
    CHOICES=["rock","paper","scissors"]; BEATS={"rock":"scissors","paper":"rock","scissors":"paper"}
    def __init__(self, player, gid): super().__init__(timeout=30); self.player=player; self.gid=gid
    async def _resolve(self, interaction, uc):
        if interaction.user.id != self.player.id: await interaction.response.send_message("not yours", ephemeral=True); return
        bc=random.choice(self.CHOICES)
        if uc==bc:
            txt=f"both {uc} — draw +{PAYOUT['rps_draw']}"; await db.record_game_result(self.gid,self.player.id,"rps","draw"); await db.adjust_balance(self.gid,self.player.id,PAYOUT["rps_draw"])
        elif self.BEATS[uc]==bc:
            bal=await db.adjust_balance(self.gid,self.player.id,PAYOUT["rps_win"]); await db.record_game_result(self.gid,self.player.id,"rps","win")
            txt=f"you {uc} / me {bc} — you win! +{PAYOUT['rps_win']} (bal {bal})"
        else:
            txt=f"you {uc} / me {bc} — I win 😏"; await db.record_game_result(self.gid,self.player.id,"rps","loss")
        for c in self.children: c.disabled=True
        await interaction.response.edit_message(content=txt, view=self); self.stop()
    @discord.ui.button(label="Rock", emoji="🪨") 
    async def rock(self,i,b): await self._resolve(i,"rock")
    @discord.ui.button(label="Paper", emoji="📄") 
    async def paper(self,i,b): await self._resolve(i,"paper")
    @discord.ui.button(label="Scissors", emoji="✂️") 
    async def scissors(self,i,b): await self._resolve(i,"scissors")

# ---------------------------------------------------------------------------
# Guess Number (kept compact)
# ---------------------------------------------------------------------------

class GuessNumberGame:
    def __init__(self, maxv, pids, vs_ai): self.target=random.randint(1,maxv); self.maxv=maxv; self.pids=pids; self.vs_ai=vs_ai; self.finished=False; self.attempts={p:0 for p in pids}; self.ai_task=None

# ---------------------------------------------------------------------------
# Trivia
# ---------------------------------------------------------------------------

class TriviaView(discord.ui.View):
    def __init__(self, player, gid, correct, options, payout):
        super().__init__(timeout=15); self.player=player; self.gid=gid; self.correct=correct; self.payout=payout; self.answered=False
        random.shuffle(options)
        for i, opt in enumerate(options[:4]):
            self.add_item(discord.ui.Button(label=opt[:80], style=discord.ButtonStyle.secondary, custom_id=str(i)))
        for child in self.children: child.callback = self.make_cb(child.label)
    def make_cb(self, label):
        async def cb(interaction):
            if interaction.user.id != self.player.id: await interaction.response.send_message("not your trivia", ephemeral=True); return
            if self.answered: return
            self.answered=True
            for c in self.children: c.disabled=True
            if label == self.correct:
                bal = await db.adjust_balance(self.gid, self.player.id, self.payout)
                await db.record_game_result(self.gid, self.player.id, "trivia", "win")
                await interaction.response.edit_message(content=f"✅ Correct! +{self.payout} coins (bal {bal})", view=self)
            else:
                await db.record_game_result(self.gid, self.player.id, "trivia", "loss")
                await interaction.response.edit_message(content=f"❌ Nope — answer was **{self.correct}**", view=self)
            self.stop()
        return cb

# ---------------------------------------------------------------------------
# Blackjack
# ---------------------------------------------------------------------------

def bj_value(hand):
    total = 0; aces=0
    for c in hand:
        if c in "JQK": total+=10
        elif c=="A": total+=11; aces+=1
        else: total+=int(c)
    while total>21 and aces: total-=10; aces-=1
    return total

class BlackjackView(discord.ui.View):
    def __init__(self, player, gid):
        super().__init__(timeout=60); self.player=player; self.gid=gid
        deck = ["A","2","3","4","5","6","7","8","9","10","J","Q","K"]*4; random.shuffle(deck); self.deck=deck
        self.phand=[deck.pop(), deck.pop()]; self.dhand=[deck.pop(), deck.pop()]
        self.finished=False
    def render(self, reveal=False):
        pv=bj_value(self.phand); dv=bj_value(self.dhand) if reveal else "?"
        dshow = ", ".join(self.dhand) if reveal else f"{self.dhand[0]}, ??"
        return f"Your hand: {', '.join(self.phand)} = **{pv}**\nDealer: {dshow}" + (f" = **{dv}**" if reveal else "")
    async def end_game(self, interaction, result_txt, result_db):
        self.finished=True
        for c in self.children: c.disabled=True
        if result_db=="win":
            bal=await db.adjust_balance(self.gid, self.player.id, PAYOUT["blackjack_win"]); result_txt+=f" +{PAYOUT['blackjack_win']} (bal {bal})"
        elif result_db=="draw":
            bal=await db.adjust_balance(self.gid, self.player.id, PAYOUT["blackjack_draw"]); result_txt+=f" +{PAYOUT['blackjack_draw']}"
        await db.record_game_result(self.gid, self.player.id, "blackjack", result_db)
        await interaction.response.edit_message(content=self.render(True)+"\n\n"+result_txt, view=self); self.stop()
    @discord.ui.button(label="Hit", style=discord.ButtonStyle.primary)
    async def hit(self, interaction, button):
        if interaction.user.id != self.player.id: await interaction.response.send_message("nope", ephemeral=True); return
        self.phand.append(self.deck.pop())
        if bj_value(self.phand) > 21:
            await self.end_game(interaction, "Bust! You lose.", "loss"); return
        await interaction.response.edit_message(content=self.render(), view=self)
    @discord.ui.button(label="Stand", style=discord.ButtonStyle.secondary)
    async def stand(self, interaction, button):
        if interaction.user.id != self.player.id: await interaction.response.send_message("nope", ephemeral=True); return
        while bj_value(self.dhand) < 17: self.dhand.append(self.deck.pop())
        pv=bj_value(self.phand); dv=bj_value(self.dhand)
        if dv>21 or pv>dv: await self.end_game(interaction, "You win!", "win")
        elif pv==dv: await self.end_game(interaction, "Push.", "draw")
        else: await self.end_game(interaction, "Dealer wins.", "loss")

# ---------------------------------------------------------------------------
# Connect4
# ---------------------------------------------------------------------------
class Connect4View(discord.ui.View):
    def __init__(self, p1, p2, gid):
        super().__init__(timeout=180)
        self.p1=p1; self.p2=p2; self.gid=gid; self.cur=p1
        self.board=[[None]*7 for _ in range(6)]
        for col in range(7):
            btn = discord.ui.Button(label=str(col+1), style=discord.ButtonStyle.secondary, row=0)
            async def cb(interaction, col=col):
                await self.drop(interaction, col)
            btn.callback = cb
            self.add_item(btn)
    def render_board(self):
        em={"R":"🔴","Y":"🟡", None:"⚫"}
        return "\n".join("".join(em[self.board[r][c]] for c in range(7)) for r in range(6))
    def check_win(self, sym):
        b=self.board
        for r in range(6):
            for c in range(4):
                if all(b[r][c+i]==sym for i in range(4)): return True
        for r in range(3):
            for c in range(7):
                if all(b[r+i][c]==sym for i in range(4)): return True
        for r in range(3):
            for c in range(4):
                if all(b[r+i][c+i]==sym for i in range(4)): return True
        for r in range(3,6):
            for c in range(4):
                if all(b[r-i][c+i]==sym for i in range(4)): return True
        return False
    async def drop(self, interaction, col):
        if interaction.user.id != self.cur.id: await interaction.response.send_message("not your turn", ephemeral=True); return
        # find lowest empty
        row=None
        for r in range(5,-1,-1):
            if self.board[r][col] is None: row=r; break
        if row is None: await interaction.response.send_message("column full", ephemeral=True); return
        sym = "R" if self.cur==self.p1 else "Y"
        self.board[row][col]=sym
        if self.check_win(sym):
            for c in self.children: c.disabled=True
            await db.record_game_result(self.gid, self.cur.id, "connect4", "win")
            loser = self.p2 if self.cur==self.p1 else self.p1
            await db.record_game_result(self.gid, loser.id, "connect4", "loss")
            bal = await db.adjust_balance(self.gid, self.cur.id, PAYOUT["connect4_win"])
            await interaction.response.edit_message(content=f"{self.render_board()}\n🎉 {self.cur.mention} wins! +{PAYOUT['connect4_win']} (bal {bal})", view=self); self.stop(); return
        if all(self.board[0][c] is not None for c in range(7)):
            for c in self.children: c.disabled=True
            await db.record_game_result(self.gid, self.p1.id, "connect4", "draw"); await db.record_game_result(self.gid, self.p2.id, "connect4", "draw")
            await db.adjust_balance(self.gid, self.p1.id, PAYOUT["connect4_draw"]); await db.adjust_balance(self.gid, self.p2.id, PAYOUT["connect4_draw"])
            await interaction.response.edit_message(content=f"{self.render_board()}\nDraw!", view=self); self.stop(); return
        self.cur = self.p2 if self.cur==self.p1 else self.p1
        await interaction.response.edit_message(content=f"{self.render_board()}\n{self.cur.mention}'s turn ({'🔴' if self.cur==self.p1 else '🟡'})", view=self)

# ---------------------------------------------------------------------------
# Wordle
# ---------------------------------------------------------------------------

WORD_LIST = ["apple","grape","mango","peach","lemon","berry","melon","guava","olive","plumb","crane","flint","brick","sword","blush","crown","ghost","flame","crisp","lucky"]

class Games(commands.Cog):
    def __init__(self, bot):
        self.bot=bot
        self.active_guess_games: dict[int, GuessNumberGame] = {}
        self.wordle_games: dict[int, tuple[str, int]] = {}  # channel_id: (word, attempts)

    # --- tictactoe ---
    @app_commands.command(name="tictactoe", description="Challenge someone to Tic-Tac-Toe")
    async def tictactoe(self, interaction: discord.Interaction, opponent: discord.Member):
        if opponent.bot or opponent.id==interaction.user.id:
            await interaction.response.send_message("Pick a real human opponent.", ephemeral=True); return
        view = TicTacToeView(interaction.user, opponent, interaction.guild_id)
        await interaction.response.send_message(f"{interaction.user.mention} (X) vs {opponent.mention} (O)", view=view)

    # --- rps ---
    @app_commands.command(name="rps", description="Play Rock Paper Scissors vs Lucy")
    async def rps(self, interaction: discord.Interaction):
        view = RPSView(interaction.user, interaction.guild_id)
        await interaction.response.send_message("Pick:", view=view)

    # --- guessnumber ---
    @app_commands.command(name="guessnumber", description="Guess the number — solo / vs member / vs Lucy")
    @app_commands.describe(opponent="race someone", vs_ai="race Lucy", max_value="1 - max")
    async def guessnumber(self, interaction: discord.Interaction, opponent: discord.Member=None, vs_ai: bool=False, max_value: app_commands.Range[int,10,1000]=100):
        if interaction.channel_id in self.active_guess_games:
            await interaction.response.send_message("game already running here", ephemeral=True); return
        if opponent and (opponent.bot or opponent.id==interaction.user.id):
            await interaction.response.send_message("invalid opponent", ephemeral=True); return
        pids={interaction.user.id}
        if opponent: pids.add(opponent.id)
        game=GuessNumberGame(max_value, pids, vs_ai)
        self.active_guess_games[interaction.channel_id]=game
        await interaction.response.send_message(f"Number 1-{max_value}. Guess in chat! 60s.")
        if vs_ai:
            game.ai_task = asyncio.create_task(self._ai_guess_loop(interaction.channel_id, interaction.guild_id, interaction.channel))
        await asyncio.sleep(60)
        if self.active_guess_games.get(interaction.channel_id) is game and not game.finished:
            game.finished=True; del self.active_guess_games[interaction.channel_id]
            if game.ai_task: game.ai_task.cancel()
            await interaction.followup.send(f"Time up! It was **{game.target}**.")
    async def _ai_guess_loop(self, channel_id, guild_id, channel):
        game=self.active_guess_games.get(channel_id); 
        if not game: return
        low,high=1,game.maxv
        try:
            while not game.finished:
                await asyncio.sleep(random.uniform(4,8))
                game=self.active_guess_games.get(channel_id)
                if not game or game.finished: return
                guess = (low+high)//2 if random.random()>0.15 else random.randint(low,high)
                if guess==game.target:
                    game.finished=True; self.active_guess_games.pop(channel_id,None)
                    await channel.send(f"Lucy guesses **{guess}** — got it 😏"); return
                elif guess < game.target: low=guess+1; await channel.send(f"Lucy: {guess} — too low")
                else: high=guess-1; await channel.send(f"Lucy: {guess} — too high")
        except asyncio.CancelledError: return

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        if message.author.bot or not message.guild: return
        # guessnumber
        game = self.active_guess_games.get(message.channel.id)
        if game and not game.finished and message.author.id in game.pids and message.content.strip().isdigit():
            guess=int(message.content.strip())
            game.attempts[message.author.id]+=1
            if guess==game.target:
                game.finished=True; del self.active_guess_games[message.channel.id]
                if game.ai_task: game.ai_task.cancel()
                await db.record_game_result(message.guild.id, message.author.id, "guessnumber","win")
                payout = PAYOUT["guessnumber_vs_player_win"] if len(game.pids)>1 else (PAYOUT["guessnumber_vs_ai_win"] if game.vs_ai else PAYOUT["guessnumber_solo_win"])
                bal=await db.adjust_balance(message.guild.id, message.author.id, payout)
                await message.reply(f"🎯 {guess}! +{payout} coins (bal {bal})", mention_author=False); return
            await message.reply("Higher ⬆️" if guess < game.target else "Lower ⬇️", mention_author=False); return
        # wordle
        if message.channel.id in self.wordle_games:
            word, tries = self.wordle_games[message.channel.id]
            guess = message.content.lower().strip()
            if len(guess)==5 and guess.isalpha():
                if guess == word:
                    del self.wordle_games[message.channel.id]
                    await db.record_game_result(message.guild.id, message.author.id, "wordle","win")
                    bal=await db.adjust_balance(message.guild.id, message.author.id, PAYOUT["wordle_win"])
                    await message.reply(f"✅ {word.upper()}! +{PAYOUT['wordle_win']} coins (bal {bal})", mention_author=False)
                    return
                # feedback squares
                res=""
                for i,ch in enumerate(guess):
                    if ch==word[i]: res+="🟩"
                    elif ch in word: res+="🟨"
                    else: res+="⬛"
                tries-=1
                if tries<=0:
                    del self.wordle_games[message.channel.id]
                    await message.reply(f"{res}\nout of tries! word was **{word}**", mention_author=False)
                else:
                    self.wordle_games[message.channel.id]=(word,tries)
                    await message.reply(f"{res} — {tries} tries left", mention_author=False)

    # --- trivia ---
    @app_commands.command(name="trivia", description="Answer a random trivia question")
    async def trivia(self, interaction: discord.Interaction):
        await interaction.response.defer()
        try:
            timeout=aiohttp.ClientTimeout(total=8)
            async with aiohttp.ClientSession(timeout=timeout) as s:
                async with s.get("https://opentdb.com/api.php?amount=1&type=multiple") as r:
                    data=await r.json()
            q=data["results"][0]
            question=html.unescape(q["question"])
            correct=html.unescape(q["correct_answer"])
            options=[correct]+[html.unescape(a) for a in q["incorrect_answers"]]
        except Exception:
            await interaction.followup.send("trivia API down, try later"); return
        view=TriviaView(interaction.user, interaction.guild_id, correct, options, PAYOUT["trivia_win"])
        await interaction.followup.send(f"🧠 {question}", view=view)

    # --- blackjack ---
    @app_commands.command(name="blackjack", description="Play Blackjack vs Lucy")
    async def blackjack(self, interaction: discord.Interaction):
        view = BlackjackView(interaction.user, interaction.guild_id)
        await interaction.response.send_message(view.render(), view=view)

    # --- connect4 ---
    @app_commands.command(name="connect4", description="Connect Four vs a member")
    async def connect4(self, interaction: discord.Interaction, opponent: discord.Member):
        if opponent.bot or opponent.id==interaction.user.id:
            await interaction.response.send_message("pick a human", ephemeral=True); return
        view = Connect4View(interaction.user, opponent, interaction.guild_id)
        await interaction.response.send_message(f"{view.render_board()}\n{interaction.user.mention}'s turn 🔴", view=view)

    # --- coinflip ---
    @app_commands.command(name="coinflip", description="Heads or tails vs Lucy")
    @app_commands.describe(choice="your call")
    @app_commands.choices(choice=[app_commands.Choice(name="Heads", value="heads"), app_commands.Choice(name="Tails", value="tails")])
    async def coinflip(self, interaction: discord.Interaction, choice: app_commands.Choice[str]):
        result = random.choice(["heads","tails"])
        if choice.value == result:
            bal = await db.adjust_balance(interaction.guild_id, interaction.user.id, PAYOUT["coinflip_win"])
            await db.record_game_result(interaction.guild_id, interaction.user.id, "coinflip", "win")
            await interaction.response.send_message(f"🪙 {result}! you win +{PAYOUT['coinflip_win']} (bal {bal})")
        else:
            await db.record_game_result(interaction.guild_id, interaction.user.id, "coinflip", "loss")
            await interaction.response.send_message(f"🪙 {result}! I win this time")

    # --- 8ball ---
    @app_commands.command(name="8ball", description="Ask Lucy a yes/no question")
    async def eightball(self, interaction: discord.Interaction, question: str):
        answers=["yeah","nah","probably","probably not","ask later","definitely","no chance","lol yes","hmm no","ask Nox"]
        await interaction.response.send_message(f"🎱 {random.choice(answers)}")

    # --- wordle ---
    @app_commands.command(name="wordle", description="Start a Wordle game in this channel")
    async def wordle(self, interaction: discord.Interaction):
        if interaction.channel_id in self.wordle_games:
            await interaction.response.send_message("wordle already running here", ephemeral=True); return
        word = random.choice(WORD_LIST)
        self.wordle_games[interaction.channel_id] = (word, 6)
        await interaction.response.send_message("Wordle started! Guess a 5-letter word in chat. 6 tries.")

    # --- economy ---
    @app_commands.command(name="balance", description="Check coins")
    async def balance(self, interaction: discord.Interaction, user: discord.Member=None):
        target=user or interaction.user
        bal=await db.get_balance(interaction.guild_id, target.id)
        await interaction.response.send_message(f"💰 {target.display_name}: **{bal}** coins")
    @app_commands.command(name="leaderboard", description="Top balances")
    async def leaderboard(self, interaction: discord.Interaction):
        rows=await db.get_leaderboard(interaction.guild_id)
        if not rows: await interaction.response.send_message("no coins yet"); return
        lines=[]
        for i,r in enumerate(rows,1):
            m=interaction.guild.get_member(r["user_id"]); name=m.display_name if m else f"User {r['user_id']}"
            lines.append(f"**{i}.** {name} — {r['balance']}")
        await interaction.response.send_message(embed=discord.Embed(title="🏆 Leaderboard", description="\n".join(lines), color=discord.Color.gold()))
    @app_commands.command(name="gamestats", description="Your game record")
    async def gamestats(self, interaction: discord.Interaction, user: discord.Member=None):
        target=user or interaction.user
        games_all=["tictactoe","rps","guessnumber","trivia","blackjack","connect4","coinflip","wordle"]
        lines=[]
        for g in games_all:
            s=await db.get_game_stats(interaction.guild_id, target.id, g)
            if s["wins"]+s["losses"]+s["draws"]>0:
                lines.append(f"**{g}** W:{s['wins']} L:{s['losses']} D:{s['draws']}")
        if not lines: lines=["no games yet"]
        await interaction.response.send_message(embed=discord.Embed(title=f"{target.display_name}'s stats", description="\n".join(lines), color=discord.Color.blurple()))

async def setup(bot): await bot.add_cog(Games(bot))

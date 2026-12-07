import asyncio
import html
import os
import random
import shutil
import tempfile
from datetime import date, datetime

import discord
import edge_tts
import requests
from discord.ext import commands
from dotenv import load_dotenv
from google import genai
from google.genai import types

from responses import handle_response

intents = discord.Intents.default()
intents.messages = True
intents.guilds = True
intents.message_content = True
intents.members = True

bot = commands.Bot(command_prefix='?', intents=intents)

load_dotenv()
FFMPEG_EXECUTABLE = os.getenv("FFMPEG_PATH") or shutil.which("ffmpeg") or "ffmpeg"
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
gemini_api_key = os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")
gemini_client = genai.Client(api_key=gemini_api_key) if gemini_api_key else None

# Ordner für Sounds
PUBLIC_SOUNDS_DIR = "sounds/public"
SECRET_SOUNDS_DIR = "sounds/secret"

def load_sounds():
    """Lädt Sounds aus den beiden Ordnern und gibt zwei Dictionaries zurück"""
    audio_files = {}
    hidden_files = {}

    # Öffentliche Sounds
    if os.path.exists(PUBLIC_SOUNDS_DIR):
        for file in os.listdir(PUBLIC_SOUNDS_DIR):
            if file.lower().endswith((".mp3", ".wav", ".ogg")):
                key = os.path.splitext(file)[0]  # Dateiname ohne Endung
                audio_files[key] = os.path.join(PUBLIC_SOUNDS_DIR, file)

    # Versteckte Sounds
    if os.path.exists(SECRET_SOUNDS_DIR):
        for file in os.listdir(SECRET_SOUNDS_DIR):
            if file.lower().endswith((".mp3", ".wav", ".ogg")):
                key = os.path.splitext(file)[0]
                hidden_files[key] = os.path.join(SECRET_SOUNDS_DIR, file)

    return audio_files, hidden_files

# Globale Dictionaries initialisieren
audio_files, hidden_files = load_sounds()

async def try_delete_message(ctx):
    """Versucht die User-Nachricht zu löschen, ignoriert Fehler."""
    try:
        await ctx.message.delete()
    except (discord.Forbidden, discord.HTTPException):
        pass

async def wait_for_dave(vc, timeout: float = 2.0) -> None:
    """Wartet kurz auf den DAVE-E2EE-Handshake, falls das Protokoll aktiv ist."""
    conn = getattr(vc, "_connection", None)
    if not conn or getattr(conn, "dave_protocol_version", 0) == 0:
        return
    deadline = asyncio.get_running_loop().time() + timeout
    while not conn.can_encrypt and asyncio.get_running_loop().time() < deadline:
        await asyncio.sleep(0.05)

async def tts_play(ctx, text: str, voice="de-DE-ConradNeural"):
    if ctx.author.voice is None:
        await ctx.send("Du musst in einem Sprachkanal sein!")
        return

    if ctx.voice_client is None:
        await ctx.author.voice.channel.connect()

    if not ctx.voice_client:
        await ctx.send("Fehler beim Verbinden zum Voice-Channel.")
        return

    # TTS erzeugen (männliche Stimme)
    with tempfile.NamedTemporaryFile(delete=False, suffix=".mp3") as tmpfile:
        filepath = tmpfile.name
    communicate = edge_tts.Communicate(text, voice)
    await communicate.save(filepath)

    def cleanup(error):
        if error:
            print(f"Voice playback error: {error}")
        try:
            os.remove(filepath)
        except OSError:
            pass

    await wait_for_dave(ctx.voice_client)
    ctx.voice_client.stop()
    audio_source = discord.FFmpegPCMAudio(
        executable=FFMPEG_EXECUTABLE,
        source=filepath
    )
    ctx.voice_client.play(audio_source, after=cleanup)

@bot.event
async def on_ready():
  print(f"Bot is ready. Logged in as {bot.user}")

@bot.event
async def on_message(message):
  if message.author == bot.user:
    return

  response = handle_response(message.content)
  if response:
    await message.channel.send(response)

  await bot.process_commands(message)

@bot.command()
@commands.has_permissions(manage_nicknames=True)
async def nick(ctx, member: discord.Member, *, new_nickname: str = None):
  if new_nickname is None:
    await ctx.send("Please provide a nickname to change to.")
    return

  try:
    await member.edit(nick=new_nickname)
    await ctx.send(
        f"Nickname for {member.mention} has been changed to **{new_nickname}**."
    )
  except discord.Forbidden:
    await ctx.send("I do not have permission to change this user's nickname.")
  except discord.HTTPException:
    await ctx.send("Failed to change the nickname due to an error.")

@bot.command()
async def join(ctx):
  await try_delete_message(ctx)
  if ctx.author.voice is None:
    await ctx.send("Du musst in einem Sprachkanal sein!")
    return
  channel = ctx.author.voice.channel
  if ctx.voice_client is not None:
    await ctx.voice_client.move_to(channel)
  else:
    await channel.connect()

@bot.command()
async def innerjoin(ctx):
  if ctx.author.voice is None:
    await ctx.send("Du musst in einem Sprachkanal sein!")
    return
  channel = ctx.author.voice.channel
  if ctx.voice_client is not None:
    await ctx.voice_client.move_to(channel)
  else:
    await channel.connect()

@bot.command()
async def play(ctx, option="", stay="y"):
    await try_delete_message(ctx)
    public_sounds, secret_sounds = load_sounds()
    all_sounds = {k.lower(): v for k, v in {**public_sounds, **secret_sounds}.items()}

    if not option:
        await ctx.send("'?play <soundname>' oder '?sounds' für die sichtbare Liste")
        return

    key = option.lower()
    if key not in all_sounds:
        await ctx.send(f"Den Sound '{option}' gibt es nicht. Benutze '?sounds' für die sichtbaren Sounds.")
        return

    filepath = all_sounds[key]

    if ctx.author.voice is None:
        await ctx.send("Du musst in einem Sprachkanal sein!")
        return

    if ctx.voice_client is None:
        await ctx.author.voice.channel.connect()

    await wait_for_dave(ctx.voice_client)
    ctx.voice_client.stop()
    audio_source = discord.FFmpegPCMAudio(
        executable=FFMPEG_EXECUTABLE,
        source=filepath
    )

    if stay.lower() == "n":
        async def leave_channel():
            if ctx.voice_client is not None:
                await ctx.voice_client.disconnect()
        ctx.voice_client.play(
            audio_source,
            after=lambda e: asyncio.run_coroutine_threadsafe(leave_channel(), bot.loop)
        )
    else:
        ctx.voice_client.play(audio_source)

@bot.command()
async def leave(ctx):
  await try_delete_message(ctx)
  if ctx.voice_client is not None:
    await ctx.voice_client.disconnect()
  else:
    await ctx.send("Ich bin in keinem Sprachkanal.")

@bot.command()
async def sounds(ctx):
    await try_delete_message(ctx)
    public_sounds, _ = load_sounds()
    if not public_sounds:
        await ctx.send("Keine öffentlichen Sounds gefunden.")
        return

    names = sorted(public_sounds.keys(), key=str.lower)
    formatted = ", ".join(f"`{name}`" for name in names)
    embed = discord.Embed(
        title=f"Verfügbare Sounds ({len(names)})",
        description=formatted[:4096],
        color=discord.Color.blurple(),
    )
    await ctx.send(embed=embed)

def run_discord_bot():
  load_dotenv()
  token = os.getenv("DISCORD_TOKEN")
  if not token:
    raise RuntimeError(
        "DISCORD_TOKEN ist nicht gesetzt! Bitte .env anlegen oder DISCORD_TOKEN als Umgebungsvariable setzen."
    )
  bot.run(token)

@bot.command()
async def tts(ctx, *, text: str):
    await try_delete_message(ctx)
    await tts_play(ctx, text)

@bot.command()
async def clock(ctx):
    await try_delete_message(ctx)
    jetzt = datetime.now().strftime("%H:%M")
    await tts_play(ctx, f"Es ist jetzt {jetzt} Uhr.")

@bot.command()
async def hop(ctx):
    await try_delete_message(ctx)
    if ctx.author.voice is None:
        await ctx.send("Du musst in einem Sprachkanal sein!")
        return

    channel = ctx.author.voice.channel
    vc = ctx.voice_client

    if vc is not None:
        await vc.disconnect()
        await asyncio.sleep(1)
        await channel.connect()
    else:
        await channel.connect()

@bot.command()
async def wetter(ctx):
    await try_delete_message(ctx)
    url = "https://api.open-meteo.com/v1/forecast?latitude=51.5142&longitude=7.4653&current_weather=true"
    r = requests.get(url).json()

    if "current_weather" in r and "temperature" in r["current_weather"]:
        temp = r["current_weather"]["temperature"]
        await tts_play(ctx, f"In Dortmund sind es {temp} Grad Celsius.")
    else:
        await ctx.send("gerade gibts kein wetter")

@bot.command()
async def luftdruck(ctx):
    await try_delete_message(ctx)
    url = (
        "https://api.open-meteo.com/v1/forecast"
        "?latitude=51.5142&longitude=7.4653"
        "&current=surface_pressure"
    )
    r = requests.get(url).json()

    current = r.get("current", {})
    pressure = current.get("surface_pressure")

    if pressure is not None:
        await tts_play(ctx, f"Der Luftdruck in Dortmund beträgt {pressure} Hektopascal.")
    else:
        await ctx.send("es gibt im moment keinen Luftdruck")

@bot.command()
async def michlgeburtstag(ctx):
    await try_delete_message(ctx)
    heute = date.today()
    ziel = date(heute.year, 5, 13)

    if heute > ziel:
        ziel = date(heute.year + 1, 5, 13)

    tage = (ziel - heute).days
    await tts_play(ctx, f"Es sind noch {tage} Tage bis Herr Michl Geburtstag hat.")

@bot.command()
async def johannesauto(ctx):
    await try_delete_message(ctx)
    heute = date.today()
    ziel = date(heute.year, 12, 3)

    if heute > ziel:
        ziel = date(heute.year + 1, 12, 3)

    tage = (ziel - heute).days
    await tts_play(ctx, f"Es sind noch {tage} Tage bis Johannes Auto fahren darf.")

# globales Dictionary für Gedächtnis
chat_memory = {}  # key: user_id oder channel_id, value: Liste von Nachrichten

@bot.command()
async def ai(ctx, *, prompt: str):
    await try_delete_message(ctx)
    if gemini_client is None:
        await ctx.send("GEMINI_API_KEY ist nicht gesetzt. Bitte in der `.env`-Datei konfigurieren.")
        return

    user_id = ctx.author.id

    # Memory initialisieren, falls noch nicht vorhanden
    if user_id not in chat_memory:
        chat_memory[user_id] = []

    # Prüfen, ob "-t" am Ende des Prompts ist
    text_only = False
    if prompt.endswith("-t"):
        text_only = True
        prompt = prompt.rsplit("-t", 1)[0].strip()  # Flag entfernen

    # Fester Prompt-Prefix für Gloopian
    prefix = (
        "Du bist Gloopian, eine hilfreiche, intelligente AI mit einem leichten lockeren Humor. "
        "Antworten sollen korrekt, klar und verständlich sein, dürfen aber manchmal locker oder humorvoll klingen. "
        "Schreibe keine unnötigen Einleitungen oder deinen Namen. "
        "Antworten können je nach Frage kurz oder ausführlich sein, aber nicht länger als nötig. "
        "Bei einfachen Fragen darfst du ein bisschen Smalltalk einfließen lassen. "
        "Gib nur den reinen Text der Antwort, nichts sonst."
    )

    # Vorherige Konversation anhängen
    conversation = "\n".join(chat_memory[user_id][-10:])  # nur die letzten 10 Nachrichten
    contents = f"{conversation}\nUser: {prompt}" if conversation else f"User: {prompt}"

    # Gemini Anfrage
    try:
        response = await gemini_client.aio.models.generate_content(
            model=GEMINI_MODEL,
            contents=contents,
            config=types.GenerateContentConfig(
                system_instruction=prefix,
                temperature=0,
            ),
        )

        answer = (response.text or "").strip()
        if not answer:
            await ctx.send("Keine Antwort von Gemini erhalten.")
            return

        # Antwort senden, je nach Flag
        if text_only:
            await ctx.send(answer)
        else:
            await tts_play(ctx, answer)

        # Chat speichern
        chat_memory[user_id].append(f"User: {prompt}")
        chat_memory[user_id].append(f"Gloopian: {answer}")

    except Exception as e:
        await ctx.send(f"Fehler bei Gemini-Anfrage: {e}")

@bot.command()
async def commands(ctx):
    # Versuche, die User-Nachricht zu löschen
    try:
        await ctx.message.delete()
    except (discord.Forbidden, discord.HTTPException):
        pass

    # Liste aller Commands
    commands_list = [
        "?ai <prompt> [-t] - Gloopian antwortet im Call. Mit -t am Ende nur als Text, ohne TTS",
        "?play <soundname> [stay=y/n] - Spielt einen Sound ab",
        "?sounds - Zeigt alle sichtbaren Sounds",
        "?tts <text> - Spricht den Text im Voice-Channel",
        "?join - Bot tritt deinem Voice-Channel bei",
        "?leave - Bot verlässt den Voice-Channel",
        "?nick <user> <nickname> - Nickname ändern (mit Berechtigung)",
        "?clock - Ansage der aktuellen Uhrzeit",
        "?hop - Bot verlässt und betritt Voice-Channel erneut",
        "?wetter - Aktuelles Wetter abrufen",
        "?luftdruck - Aktuellen Luftdruck abrufen",
        "?meow - Meow",
        "?michlgeburtstag - Tage bis Michl Geburtstag",
        "?johannesauto - Tage bis Johannes Auto fahren darf",
        "?trivia - Startet eine Trivia-Frage"
    ]

    help_message = "**Verfügbare Commands:**\n" + "\n".join(commands_list)
    await ctx.send(help_message)

@bot.command()
async def meow(ctx):
    await try_delete_message(ctx)
    meows = ", ".join(["miau"] * random.randint(1, 10))
    await tts_play(ctx, meows)


def fetch_trivia_question():
    url = "https://opentdb.com/api.php?amount=1&type=multiple"
    response = requests.get(url)
    data = response.json()

    if data["response_code"] != 0:
        return None

    question_data = data["results"][0]
    question = html.unescape(question_data["question"])
    correct_answer = html.unescape(question_data["correct_answer"])
    options = [html.unescape(opt) for opt in question_data["incorrect_answers"]] + [correct_answer]
    random.shuffle(options)

    letters = ["A", "B", "C", "D"]
    answer_mapping = dict(zip(letters, options))
    correct_letter = [k for k, v in answer_mapping.items() if v == correct_answer][0]

    return {
        "question": question,
        "category": question_data["category"],
        "difficulty": question_data["difficulty"],
        "options": answer_mapping,
        "correct_letter": correct_letter,
        "correct_answer": correct_answer
    }

@bot.command(name="trivia")
async def trivia(ctx):
    data = fetch_trivia_question()
    if not data:
        await ctx.send("Fehler beim Laden der Trivia-Frage. 😢")
        return

    # Frage formatieren
    embed = discord.Embed(
        title=f"Trivia Zeit! 🎮📚",
        description=f"**Kategorie:** {data['category']}\n**Schwierigkeit:** {data['difficulty']}\n\n**{data['question']}**",
        color=discord.Color.blue()
    )
    for letter, option in data["options"].items():
        embed.add_field(name=letter, value=option, inline=False)

    msg = await ctx.send(embed=embed)

    # Check-Funktion für Antwort
    def check(m):
        return m.author == ctx.author and m.content.upper() in data["options"].keys()

    try:
        answer_msg = await bot.wait_for('message', check=check, timeout=30.0)
        if answer_msg.content.upper() == data["correct_letter"]:
            await ctx.send(f"✅ Richtig! Die Antwort war **{data['correct_answer']}**.")
        else:
            await ctx.send(f"❌ Falsch! Die richtige Antwort ist **{data['correct_answer']}**.")
    except:
        await ctx.send(f"⏰ Zeit abgelaufen! Die richtige Antwort war **{data['correct_answer']}**.")


if __name__ == "__main__":
    try:
        run_discord_bot()
    except Exception as e:
        print(f"Ein Fehler ist aufgetreten: {e}")

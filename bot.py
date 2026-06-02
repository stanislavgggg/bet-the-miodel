"""
bot.py — Beat the Model

CRO fixes:
  - Hook uses real % stat from DB (not hardcoded "past 2")
  - Loss acknowledged with empathy + recovery message
  - Share prompt after unlock
  - Rank shown in /streak
  - /today admin shows picks count before result is set
  - Draw mechanic explained to users
"""
import re
import asyncio, logging, os, sys, atexit
from functools import lru_cache
from telegram import Update, InlineKeyboardMarkup, InlineKeyboardButton, WebAppInfo
from telegram.ext import Application, CommandHandler, MessageHandler, ContextTypes, filters
from telegram.constants import ParseMode
from telegram.error import Conflict, NetworkError
from config import BOT_TOKEN, BOT_USERNAME, MINI_APP_URL, CHANNEL_URL, STREAK_UNLOCK
import storage
from api_server import set_bot, start_api_thread

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)

LOCK_FILE = "/tmp/beatthemodel.lock"

def _check_lock() -> None:
    if os.path.exists(LOCK_FILE):
        try:
            pid = int(open(LOCK_FILE).read().strip())
            os.kill(pid, 0)
            logger.critical(f"Already running (PID {pid}). Exiting.")
            sys.exit(1)
        except (ProcessLookupError, ValueError):
            os.remove(LOCK_FILE)
    with open(LOCK_FILE, "w") as f:
        f.write(str(os.getpid()))
    atexit.register(lambda: os.path.exists(LOCK_FILE) and os.remove(LOCK_FILE))

_check_lock()

@lru_cache(maxsize=1)
def _admin_ids() -> frozenset[int]:
    raw = os.environ.get("ADMIN_IDS", "")
    return frozenset(int(x.strip()) for x in raw.split(",") if x.strip().isdigit())

def _is_admin(uid: int) -> bool:
    return uid in _admin_ids()

def _md_safe(text: str) -> str:
    return re.sub(r"[*_`\[\]]", "", text or "")

def _play_btn() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[
        InlineKeyboardButton("⚔️ Play today's match", web_app=WebAppInfo(url=MINI_APP_URL))
    ]])

def _channel_btn() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[
        InlineKeyboardButton("🔑 Enter the channel →", url=CHANNEL_URL)
    ]])

def _play_and_channel_btn() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("⚔️ Play today's match", web_app=WebAppInfo(url=MINI_APP_URL))],
        [InlineKeyboardButton("🔑 Channel →", url=CHANNEL_URL)],
    ])

def _hook_text() -> str:
    """CRO: use real % from DB, not hardcoded phrase."""
    gs = storage.global_stats()
    top = gs.get("top_streak", 0)
    total = gs.get("total_users", 0)
    unlocked = gs.get("unlocked", 0)

    if total > 50:
        unlock_pct = round(unlocked / total * 100) if total else 0
        streak_line = f"Only *{unlock_pct}%* of players have hit a {STREAK_UNLOCK}-day streak."
    else:
        streak_line = "Most players don't make it past day 2."

    top_line = f"Current record: *{top} days.*\n\n" if top >= 3 else ""

    return (
        "⚔️ *Beat the Model*\n\n"
        "Every day one match. The AI predicts. You predict.\n"
        "Result decides who's right.\n\n"
        f"{top_line}"
        f"{streak_line}\n"
        f"Win *{STREAK_UNLOCK} in a row* → unlock the channel.\n\n"
        "Today's match is ready 👇"
    )

# ── /start ────────────────────────────────────────────────────────────────────
async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = update.effective_user
    storage.update_user(user.id, username=user.username, first_name=user.first_name)
    u = storage.get_user(user.id)

    if u.get("channel_unlocked"):
        streak = u.get("streak", 0)
        await update.message.reply_text(
            f"🔥 Streak: *{streak}* | You're in the channel 🏆\n\nToday's match 👇",
            parse_mode=ParseMode.MARKDOWN,
            reply_markup=_play_and_channel_btn(),
        )
        return

    await update.message.reply_text(
        _hook_text(), parse_mode=ParseMode.MARKDOWN, reply_markup=_play_btn(),
    )

async def cmd_play(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await cmd_start(update, context)

# ── /streak ───────────────────────────────────────────────────────────────────
async def cmd_streak(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user     = update.effective_user
    u        = storage.get_user(user.id)
    streak   = u.get("streak", 0)
    best     = u.get("best_streak", 0)
    wins     = u.get("wins", 0)
    losses   = u.get("losses", 0)
    draws    = u.get("draws", 0)
    total    = wins + losses + draws
    pct      = int(wins / total * 100) if total else 0
    unlocked = u.get("channel_unlocked", False)

    # Rank in leaderboard
    board = storage.leaderboard(200)
    rank  = next((i + 1 for i, b in enumerate(board) if b["user_id"] == user.id), None)
    rank_str = f"🏅 Rank: *#{rank}*\n" if rank else ""

    lines = [
        "📊 *Your record vs The Model*\n",
        f"🔥 Current streak: *{streak}*",
        f"🏆 Best: *{best}*",
        rank_str,
        f"✅ Wins: *{wins}*  ❌ Losses: *{losses}*  🤝 Draws: *{draws}*",
        f"🎯 Win rate: *{pct}%*",
    ]
    if unlocked:
        lines.append("\n👑 *Channel unlocked.*")
    else:
        remaining = STREAK_UNLOCK - streak
        lines.append(f"\n_{remaining} more consecutive win{'s' if remaining != 1 else ''} to unlock._")
        lines.append("_Note: Draw picks freeze the streak — only home/away wins count._")

    kb = _play_and_channel_btn() if unlocked else _play_btn()
    await update.message.reply_text(
        "\n".join(l for l in lines if l),
        parse_mode=ParseMode.MARKDOWN, reply_markup=kb,
    )

# ── /leaderboard ──────────────────────────────────────────────────────────────
async def cmd_leaderboard(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    board  = storage.leaderboard(10)
    gs     = storage.global_stats()
    medals = ["🥇","🥈","🥉"] + ["  "] * 10
    lines  = ["🏆 *Beat the Model — Top Streaks*\n"]
    for i, u in enumerate(board):
        name  = _md_safe(u.get("first_name") or f"Player {i + 1}")
        crown = " 👑" if u.get("channel_unlocked") else ""
        lines.append(f"{medals[i]} {name}{crown} — streak *{u['streak']}* | {u['wins']}W/{u['losses']}L")
    lines.append(f"\n📊 Humans beat AI: *{gs['human_win_rate']}%* of picks")
    lines.append(f"Players today: *{gs['today_picks']}*")
    await update.message.reply_text("\n".join(lines), parse_mode=ParseMode.MARKDOWN)

# ── Admin commands ─────────────────────────────────────────────────────────────

async def cmd_result(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not _is_admin(update.effective_user.id):
        return
    args = context.args
    if not args or args[0] not in ("home", "draw", "away"):
        await update.message.reply_text("Usage: /result <home|draw|away>")
        return

    outcome = args[0]
    from match_engine import set_result, get_cached_match
    from api_server import _score_all_users, _notify_results, _score_lock, _scored_dates

    cached = get_cached_match()
    if not cached:
        await update.message.reply_text("❌ No match cached for today.")
        return

    today = cached["date"]
    with _score_lock:
        if today in _scored_dates:
            await update.message.reply_text(f"⚠️ Already scored for {today}.")
            return
        _scored_dates.add(today)

    set_result(outcome)
    scored = _score_all_users(outcome, cached)
    _notify_results(outcome, cached)
    gs = storage.global_stats()
    await update.message.reply_text(
        f"✅ *Result: {outcome}*\n"
        f"Scored: {scored} players\n"
        f"Today's total picks: {gs['today_picks']}",
        parse_mode=ParseMode.MARKDOWN,
    )

async def cmd_today(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not _is_admin(update.effective_user.id):
        return
    from match_engine import get_cached_match
    gs     = storage.global_stats()
    cached = get_cached_match()
    if cached:
        m         = cached["match"]
        match_str = f"{m['home']} vs {m['away']} ({m['league']})"
        ai_pick   = cached["ai"]["pick"]
        result    = cached.get("result") or "⏳ pending"
    else:
        match_str = "No match cached yet"
        ai_pick   = "—"
        result    = "—"
    await update.message.reply_text(
        "📅 *Today*\n\n"
        f"Match: {match_str}\n"
        f"AI pick: {ai_pick}\n"
        f"Result: {result}\n\n"
        f"Picks submitted: *{gs['today_picks']}*\n"
        f"Total users: *{gs['total_users']}*\n"
        f"Channel unlocked: *{gs['unlocked']}*\n"
        f"Top streak: *{gs['top_streak']}*",
        parse_mode=ParseMode.MARKDOWN,
    )

async def cmd_stats(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not _is_admin(update.effective_user.id):
        return
    gs = storage.global_stats()
    await update.message.reply_text(
        "📊 *Beat the Model*\n\n"
        f"Users: *{gs['total_users']}*\n"
        f"Total picks: *{gs['total_picks']}*\n"
        f"Today: *{gs['today_picks']}*\n"
        f"Unlocked: *{gs['unlocked']}*\n"
        f"Human win rate: *{gs['human_win_rate']}%*\n"
        f"Top streak: *{gs['top_streak']}*",
        parse_mode=ParseMode.MARKDOWN,
    )

async def cmd_policy(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.message.reply_text(
        "🔒 *Privacy Policy*\n\n"
        "Beat the Model stores only your Telegram ID, streak, and pick history. "
        "No payment data or personal information beyond game state.",
        parse_mode=ParseMode.MARKDOWN,
    )

# ── Free-text ──────────────────────────────────────────────────────────────────
async def handle_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user     = update.effective_user
    picked   = storage.has_picked_today(user.id)
    unlocked = storage.get_user(user.id).get("channel_unlocked", False)
    text     = "You've already picked today. Result posts after the match 👇" if picked \
               else "Today's match is ready 👇"
    kb = _play_and_channel_btn() if unlocked else _play_btn()
    await update.message.reply_text(text, reply_markup=kb)

# ── Post-init ─────────────────────────────────────────────────────────────────
async def post_init(application: Application) -> None:
    from telegram import BotCommand
    await application.bot.set_my_commands([
        BotCommand("start",       "Today's match"),
        BotCommand("play",        "Open the game"),
        BotCommand("streak",      "Your record vs AI"),
        BotCommand("leaderboard", "Top streaks"),
        BotCommand("policy",      "Privacy policy"),
    ])
    loop = asyncio.get_event_loop()
    set_bot(application.bot, loop)
    start_api_thread()
    logger.info(f"Beat the Model ready — @{BOT_USERNAME}")

# ── Main ──────────────────────────────────────────────────────────────────────
def main() -> None:
    app = Application.builder().token(BOT_TOKEN).post_init(post_init).build()
    app.add_handler(CommandHandler("start",       cmd_start))
    app.add_handler(CommandHandler("play",        cmd_play))
    app.add_handler(CommandHandler("streak",      cmd_streak))
    app.add_handler(CommandHandler("leaderboard", cmd_leaderboard))
    app.add_handler(CommandHandler("result",      cmd_result))
    app.add_handler(CommandHandler("today",       cmd_today))
    app.add_handler(CommandHandler("stats",       cmd_stats))
    app.add_handler(CommandHandler("policy",      cmd_policy))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text))

    async def _err(update, context):
        if isinstance(context.error, (Conflict, NetworkError)):
            logger.warning(f"Recoverable: {context.error}")
            return
        logger.exception(context.error)

    app.add_error_handler(_err)
    app.run_polling(drop_pending_updates=True)

if __name__ == "__main__":
    main()

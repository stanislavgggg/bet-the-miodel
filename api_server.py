"""
api_server.py — Beat the Model
Flask API for Mini App ↔ Bot communication.

CRO fixes:
  - Draw = streak freezes (not wins, not resets) — closes the exploit
  - Loss notification with empathy + recovery framing
  - Mini-rank included in result notification
  - Share prompt after channel unlock
  - Idempotency guard prevents double-scoring
"""
import asyncio, logging, threading
from flask import Flask, request, jsonify
from config import API_SECRET, API_PORT, CHANNEL_URL
import storage
from match_engine import get_daily_match, set_result, get_cached_match

logger = logging.getLogger(__name__)
app    = Flask(__name__)

_bot_instance = None
_loop:  asyncio.AbstractEventLoop | None = None
_scored_dates: set[str] = set()
_score_lock = threading.Lock()

def set_bot(bot, loop: asyncio.AbstractEventLoop) -> None:
    global _bot_instance, _loop
    _bot_instance = bot
    _loop = loop

def _auth() -> bool:
    return request.headers.get("X-Secret") == API_SECRET

def _run_async(coro, timeout: int = 25):
    if _loop and _loop.is_running():
        return asyncio.run_coroutine_threadsafe(coro, _loop).result(timeout=timeout)
    return asyncio.run(coro)


# ── GET /match ────────────────────────────────────────────────────────────────

@app.route("/match")
def get_match():
    if not _auth():
        return jsonify({"error": "unauthorized"}), 401
    raw = request.args.get("user_id")
    if not raw:
        return jsonify({"error": "user_id required"}), 400
    try:
        user_id = int(raw)
    except ValueError:
        return jsonify({"error": "user_id must be integer"}), 400

    try:
        data = _run_async(get_daily_match())
    except Exception as e:
        logger.error(f"/match: {e}")
        return jsonify({"error": "match unavailable"}), 503

    u          = storage.get_user(user_id)
    has_picked = storage.has_picked_today(user_id)

    # Compute rank for leaderboard context
    board = storage.leaderboard(200)
    rank  = next((i + 1 for i, b in enumerate(board) if b["user_id"] == user_id), None)

    return jsonify({
        "match":             data["match"],
        "ai":                data["ai"],
        "date":              data["date"],
        "result":            data.get("result"),
        "user_pick":         u.get("today_pick") if has_picked else None,
        "has_picked":        has_picked,
        "streak":            u.get("streak", 0),
        "best_streak":       u.get("best_streak", 0),
        "wins":              u.get("wins", 0),
        "losses":            u.get("losses", 0),
        "draws":             u.get("draws", 0),
        "channel_unlocked":  u.get("channel_unlocked", False),
        "channel_url":       CHANNEL_URL if u.get("channel_unlocked") else None,
        "rank":              rank,
    })


# ── POST /pick ────────────────────────────────────────────────────────────────

@app.route("/pick", methods=["POST"])
def save_pick():
    if not _auth():
        return jsonify({"error": "unauthorized"}), 401
    body    = request.get_json(silent=True) or {}
    raw_uid = body.get("user_id")
    pick    = body.get("pick")

    if not raw_uid or pick not in ("home", "draw", "away"):
        return jsonify({"error": "user_id and pick (home|draw|away) required"}), 400
    try:
        user_id = int(raw_uid)
    except (ValueError, TypeError):
        return jsonify({"error": "user_id must be integer"}), 400

    if storage.has_picked_today(user_id):
        existing = storage.get_user(user_id).get("today_pick")
        return jsonify({"saved": False, "reason": "already_picked", "pick": existing}), 409

    storage.save_pick(user_id, pick)
    u = storage.get_user(user_id)
    return jsonify({"saved": True, "pick": pick, "streak": u.get("streak", 0)})


# ── GET /leaderboard ──────────────────────────────────────────────────────────

@app.route("/leaderboard")
def get_leaderboard():
    if not _auth():
        return jsonify({"error": "unauthorized"}), 401
    board = storage.leaderboard(10)
    gs    = storage.global_stats()
    return jsonify({
        "leaderboard": [
            {
                "rank":             i + 1,
                "name":             u.get("first_name") or f"Player {i + 1}",
                "streak":           u.get("streak", 0),
                "best_streak":      u.get("best_streak", 0),
                "wins":             u.get("wins", 0),
                "losses":           u.get("losses", 0),
                "channel_unlocked": u.get("channel_unlocked", False),
            }
            for i, u in enumerate(board)
        ],
        "global": gs,
    })


# ── POST /admin/result ────────────────────────────────────────────────────────

@app.route("/admin/result", methods=["POST"])
def admin_result():
    body   = request.get_json(silent=True) or {}
    secret = body.get("secret") or request.headers.get("X-Secret")
    if secret != API_SECRET:
        return jsonify({"error": "unauthorized"}), 401
    outcome = body.get("outcome")
    if outcome not in ("home", "draw", "away"):
        return jsonify({"error": "outcome must be home|draw|away"}), 400

    cached = get_cached_match()
    if not cached:
        return jsonify({"error": "no match cached for today"}), 404

    today = cached["date"]
    with _score_lock:
        if today in _scored_dates:
            return jsonify({"error": "already scored", "date": today}), 409
        _scored_dates.add(today)

    set_result(outcome)
    scored = _score_all_users(outcome, cached)
    _notify_results(outcome, cached)
    return jsonify({"ok": True, "outcome": outcome, "scored": scored, "date": today})


# ── Scoring ───────────────────────────────────────────────────────────────────

def _score_all_users(outcome: str, cached: dict) -> int:
    """
    CRO FIX: Draw = streak freeze.
    Only home/away wins count toward streak.
    Draw doesn't reset streak, doesn't increment it.
    This closes the "always pick draw" exploit.
    """
    ai_pick = cached["ai"]["pick"]
    today   = cached["date"]
    count   = 0
    for u in storage.get_all_users():
        if u.get("today_date") == today and u.get("today_pick"):
            storage.record_result(u["user_id"], u["today_pick"], ai_pick, outcome)
            count += 1
    return count


def _notify_results(outcome: str, cached: dict) -> None:
    if _bot_instance and _loop:
        asyncio.run_coroutine_threadsafe(_do_notify(outcome, cached), _loop)


async def _do_notify(outcome: str, cached: dict) -> None:
    from telegram import InlineKeyboardMarkup, InlineKeyboardButton
    import re as _re

    def _md(s: str) -> str:
        """Strip Markdown-breaking chars from API-sourced team names.
        An unescaped _ * [ ] ` makes Telegram reject the whole message,
        meaning the user gets NO result notification at all."""
        return _re.sub(r"[*_`\[\]]", "", str(s or ""))

    match   = cached["match"]
    ai_pick = cached["ai"]["pick"]
    today   = cached["date"]
    home_s  = _md(match["home"])
    away_s  = _md(match["away"])
    label   = {"home": home_s, "draw": "Draw", "away": away_s}

    # For rank context in notifications
    board = storage.leaderboard(200)
    rank_map = {u["user_id"]: i + 1 for i, u in enumerate(board)}

    DELAY = 0.05  # 20 msg/sec — safe under Telegram 30/sec limit

    for u in storage.get_all_users():
        if u.get("today_date") != today or not u.get("today_pick"):
            continue

        user_pick    = u["today_pick"]
        user_correct = user_pick == outcome
        ai_correct   = ai_pick   == outcome

        # Re-fetch after record_result for current streak
        u_fresh = storage.get_user(u["user_id"])
        streak  = u_fresh.get("streak", 0)
        best    = u_fresh.get("best_streak", 0)
        rank    = rank_map.get(u["user_id"])

        just_unlocked = (
            u_fresh.get("channel_unlocked")
            and not u.get("channel_unlocked")
            and not u_fresh.get("channel_sent")
        )

        result_line = (
            f"⚽ *{home_s} vs {away_s}*\n"
            f"Result: *{label[outcome]}*\n"
            f"Your pick: {label[user_pick]} | AI: {label[ai_pick]}"
        )

        # CRO: draw is now streak-freeze, communicate this clearly
        if user_pick == outcome == ai_pick:
            # Both right same pick
            verdict = f"🤝 *Both right — streak holds at {streak}.*"
        elif not user_correct and not ai_correct:
            # Both wrong
            verdict = f"🤝 *Both wrong — streak holds at {streak}.*"
        elif user_correct and not ai_correct:
            # User beat AI
            verdict = f"🏆 *You beat the Model!*\nStreak: *{streak}* 🔥"
            if rank:
                verdict += f"\nRank: *#{rank}* overall"
        elif ai_correct and not user_correct:
            # AI won — empathetic recovery framing
            if best >= 3:
                verdict = f"🤖 The Model got this one.\n\nYou had a {best}-day streak. Come back tomorrow — streaks reset, the edge doesn't."
            elif streak == 0 and u.get("streak", 0) > 0:
                streak_lost = u.get("streak", 0)
                verdict = f"🤖 {streak_lost} days. Tough one.\n\nStreak reset. Back to zero — but you know what to look for now."
            else:
                verdict = "🤖 The Model wins this one. Come back tomorrow."
        elif user_pick == outcome and user_pick == "draw":
            # User picked draw correctly — streak freeze (user didn't "beat" AI per new rules)
            verdict = f"🤝 *Correct call — but draws freeze the streak.*\nStreak stays at {streak}. Home or away wins count."
        else:
            verdict = f"Streak at *{streak}*."

        channel_btn = None
        if just_unlocked:
            verdict += "\n\n🔓 *3-day streak — channel unlocked!*"
            # Share prompt
            share_text = "I just beat the AI 3 days in a row on Beat the Model 🏆\n\nCan you keep a streak? @BeatTheModelBot"
            channel_btn = InlineKeyboardMarkup([
                [InlineKeyboardButton("🔑 Enter the channel", url=CHANNEL_URL)],
                [InlineKeyboardButton("📤 Share your streak", url=f"https://t.me/share/url?text={share_text.replace(' ', '%20')}")],
            ])
            storage.update_user(u["user_id"], channel_sent=True)
        elif streak > 0 and streak % 5 == 0:
            # Milestone share prompt every 5 days
            share_text = f"Day {streak} streak on Beat the Model 🔥 Can you beat my record? @BeatTheModelBot"
            channel_btn = InlineKeyboardMarkup([[
                InlineKeyboardButton("📤 Share streak", url=f"https://t.me/share/url?text={share_text.replace(' ', '%20')}")
            ]])

        try:
            await _bot_instance.send_message(
                chat_id=u["user_id"],
                text=f"{result_line}\n\n{verdict}",
                parse_mode="Markdown",
                reply_markup=channel_btn,
                disable_web_page_preview=True,
            )
        except Exception as e:
            logger.warning(f"Notify user={u['user_id']}: {e}")

        await asyncio.sleep(DELAY)


def run_api() -> None:
    app.run(host="0.0.0.0", port=API_PORT, debug=False, use_reloader=False)

def start_api_thread() -> None:
    t = threading.Thread(target=run_api, daemon=True, name="flask-api")
    t.start()
    logger.info(f"API running on :{API_PORT}")

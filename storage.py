"""
storage.py — Beat the Model
Thread-safe JSON persistence.

CRO fix: Draw = streak FREEZE (doesn't count as win, doesn't reset).
Only home/away wins that the user got right while AI was wrong count toward streak.
This closes the "always pick draw" exploit.
"""
import json, os, time, logging, threading
from datetime import date
from config import DB_PATH, State

logger = logging.getLogger(__name__)
_db:   dict           = {}
_lock: threading.RLock = threading.RLock()

def _load() -> None:
    global _db
    if os.path.exists(DB_PATH):
        try:
            with open(DB_PATH) as f:
                _db = json.load(f)
        except Exception as e:
            logger.error(f"DB load: {e}")
            _db = {}

_last_save: float = 0.0

def _save(force: bool = False) -> None:
    global _last_save
    now = time.time()
    if not force and now - _last_save < 2.0:
        return
    _last_save = now
    try:
        tmp = DB_PATH + ".tmp"
        with open(tmp, "w") as f:
            json.dump(_db, f, indent=2)
        os.replace(tmp, DB_PATH)
    except Exception as e:
        logger.error(f"DB save: {e}")

_load()

def _default(user_id: int) -> dict:
    return {
        "user_id":          user_id,
        "username":         None,
        "first_name":       None,
        "state":            State.NEW,
        "created_at":       time.time(),
        "streak":           0,
        "best_streak":      0,
        "last_play_date":   None,
        "wins":             0,    # user beat AI (home/away only)
        "losses":           0,    # AI beat user
        "draws":            0,    # both right or both wrong (streak frozen)
        "today_pick":       None,
        "today_date":       None,
        "channel_unlocked": False,
        "channel_sent":     False,
    }

def get_user(user_id: int) -> dict:
    with _lock:
        key = str(user_id)
        if key not in _db:
            _db[key] = _default(user_id)
            _save()
        return dict(_db[key])

def update_user(user_id: int, **kwargs) -> None:
    with _lock:
        key = str(user_id)
        if key not in _db:
            _db[key] = _default(user_id)
        _db[key].update(kwargs)
        _save()

def has_picked_today(user_id: int) -> bool:
    return get_user(user_id).get("today_date") == date.today().isoformat()

def save_pick(user_id: int, pick: str) -> None:
    update_user(user_id, today_pick=pick, today_date=date.today().isoformat(), state=State.ACTIVE)

def record_result(user_id: int, user_pick: str, ai_pick: str, actual: str) -> str:
    """
    Atomic read-modify-write.

    Win   = user correct, AI wrong → streak +1
    Loss  = AI correct, user wrong → streak = 0
    Draw  = both correct OR both wrong → streak FROZEN (no change)
            ALSO: user picks "draw" correctly → streak frozen (anti-exploit)

    Returns: "win" | "loss" | "draw"
    """
    with _lock:
        key = str(user_id)
        if key not in _db:
            _db[key] = _default(user_id)
        u = _db[key]

        user_correct = user_pick == actual
        ai_correct   = ai_pick   == actual
        today_str    = date.today().isoformat()
        u["last_play_date"] = today_str

        # Anti-exploit: picking "draw" and being correct = draw result (streak frozen)
        # even if AI was wrong. This removes the incentive to always pick draw.
        if user_correct and not ai_correct and user_pick != "draw":
            # Clean win — user beat AI with a home/away call
            new_streak = u["streak"] + 1
            u["streak"]      = new_streak
            u["best_streak"] = max(u["best_streak"], new_streak)
            u["wins"]       += 1
            from config import STREAK_UNLOCK
            if new_streak >= STREAK_UNLOCK:
                u["channel_unlocked"] = True
            _save()
            return "win"

        elif ai_correct and not user_correct:
            # AI beat user
            u["streak"]  = 0
            u["losses"] += 1
            _save()
            return "loss"

        else:
            # Draw: both right, both wrong, or user picked draw correctly
            u["draws"] += 1
            _save()
            return "draw"

def is_channel_unlocked(user_id: int) -> bool:
    return get_user(user_id).get("channel_unlocked", False)

def get_all_users() -> list[dict]:
    with _lock:
        return [dict(u) for u in _db.values()]

def leaderboard(n: int = 10) -> list[dict]:
    users = [u for u in get_all_users() if u.get("wins", 0) + u.get("losses", 0) > 0]
    return sorted(users, key=lambda u: (-u.get("streak", 0), -u.get("wins", 0)))[:n]

def global_stats() -> dict:
    users       = get_all_users()
    total_picks = sum(u.get("wins",0) + u.get("losses",0) + u.get("draws",0) for u in users)
    total_wins  = sum(u.get("wins",0) for u in users)
    today_str   = date.today().isoformat()
    today_picks = sum(1 for u in users if u.get("today_date") == today_str)
    unlocked    = sum(1 for u in users if u.get("channel_unlocked"))
    board       = leaderboard(1)
    top_streak  = board[0].get("streak", 0) if board else 0
    return {
        "total_users":    len(users),
        "total_picks":    total_picks,
        "today_picks":    today_picks,
        "unlocked":       unlocked,
        "human_win_rate": round(total_wins / total_picks * 100) if total_picks else 0,
        "top_streak":     top_streak,
    }

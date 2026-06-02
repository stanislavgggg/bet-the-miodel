"""
match_engine.py — Beat the Model
Selects ONE match per day. AI makes a prediction with reasoning.
Caches everything so the same match/prediction is shown to all users.

Match of the day: picked at midnight UTC, locked in until result.
AI prediction: generated once, cached.
"""
import json, logging, os, asyncio
import httpx
from datetime import date
from config import ANTHROPIC_KEY, AI_MODEL, AI_MAX_TOKENS, RAPIDAPI_KEY, FOOTBALL_API_HOST, MATCH_CACHE

logger = logging.getLogger(__name__)
FOOTBALL_BASE = f"https://{FOOTBALL_API_HOST}"
ANTHROPIC_URL = "https://api.anthropic.com/v1/messages"

_cache: dict = {}
_gen_lock = asyncio.Lock()  # guard generate-and-cache critical section

def _load_cache():
    global _cache
    if os.path.exists(MATCH_CACHE):
        try:
            with open(MATCH_CACHE) as f:
                _cache = json.load(f)
        except Exception:
            _cache = {}

def _save_cache():
    try:
        with open(MATCH_CACHE, "w") as f:
            json.dump(_cache, f, indent=2)
    except Exception as e:
        logger.error(f"Cache save: {e}")

_load_cache()

TODAY = lambda: date.today().isoformat()


# ── Fetch upcoming matches ────────────────────────────────────────────────────

async def _fetch_upcoming() -> list[dict]:
    if not RAPIDAPI_KEY:
        return _fallback_matches()
    try:
        async with httpx.AsyncClient(timeout=12.0) as client:
            r = await client.get(
                f"{FOOTBALL_BASE}/football-current-live",
                headers={
                    "x-rapidapi-key":  RAPIDAPI_KEY,
                    "x-rapidapi-host": FOOTBALL_API_HOST,
                },
            )
            r.raise_for_status()
            data = r.json()
        matches = []
        for m in (data.get("response") or {}).get("live") or []:
            home = m.get("home") or {}
            away = m.get("away") or {}
            if home.get("name") and away.get("name"):
                matches.append({
                    "home":   home["name"],
                    "away":   away["name"],
                    "league": str(m.get("leagueId", "Premier League")),
                    "time":   m.get("time", "20:45"),
                })
        return matches if matches else _fallback_matches()
    except Exception as e:
        logger.error(f"Football API: {e}")
        return _fallback_matches()


def _fallback_matches() -> list[dict]:
    """Rotating set of real fixtures — updates weekly manually or via env."""
    from datetime import date
    day = date.today().weekday()
    fixtures = [
        {"home": "Arsenal",       "away": "Chelsea",          "league": "Premier League",  "time": "20:00"},
        {"home": "Real Madrid",   "away": "Atletico Madrid",  "league": "La Liga",          "time": "21:00"},
        {"home": "Bayern Munich", "away": "Dortmund",         "league": "Bundesliga",       "time": "18:30"},
        {"home": "PSG",           "away": "Marseille",        "league": "Ligue 1",          "time": "21:00"},
        {"home": "Man City",      "away": "Liverpool",        "league": "Premier League",   "time": "17:30"},
        {"home": "Inter Milan",   "away": "Juventus",         "league": "Serie A",          "time": "20:45"},
        {"home": "Barcelona",     "away": "Sevilla",          "league": "La Liga",          "time": "21:00"},
    ]
    return [fixtures[day % len(fixtures)]]


# ── AI prediction ─────────────────────────────────────────────────────────────

async def _generate_ai_prediction(match: dict) -> dict:
    """AI picks home/draw/away with short reasoning. Returns dict."""
    prompt = f"""You are a football prediction model called "The Model".
Predict the outcome of this match:

{match['home']} vs {match['away']} ({match['league']})

Analyze based on: current form, head-to-head history, home advantage, league position, squad depth.

Respond ONLY as JSON, no markdown:
{{
  "pick": "home" | "draw" | "away",
  "confidence": "High" | "Medium" | "Low",
  "reasoning": "2-3 sharp sentences explaining the pick. Be specific about why.",
  "home_win_pct": <int 0-100>,
  "draw_pct": <int 0-100>,
  "away_win_pct": <int 0-100>
}}

The three percentages must sum to 100."""

    headers = {
        "x-api-key":         ANTHROPIC_KEY,
        "anthropic-version": "2023-06-01",
        "content-type":      "application/json",
    }
    payload = {
        "model": AI_MODEL, "max_tokens": AI_MAX_TOKENS,
        "messages": [{"role": "user", "content": prompt}],
    }
    try:
        async with httpx.AsyncClient(timeout=20.0) as client:
            resp = await client.post(ANTHROPIC_URL, headers=headers, json=payload)
            resp.raise_for_status()
            raw = resp.json()["content"][0]["text"].strip()
            raw = raw.replace("```json", "").replace("```", "").strip()
            data = json.loads(raw)

            # Normalize + validate every field the Mini App depends on.
            # A missing field would render "undefined%" / "undefined confidence"
            # in the UI — silent quality degradation. Fail closed to fallback.
            pick = data.get("pick")
            if pick not in ("home", "draw", "away"):
                raise ValueError(f"bad pick: {pick!r}")

            def _pct(key: str) -> int:
                v = data.get(key)
                if not isinstance(v, (int, float)):
                    raise ValueError(f"bad {key}: {v!r}")
                return max(0, min(100, int(v)))

            h, d, a = _pct("home_win_pct"), _pct("draw_pct"), _pct("away_win_pct")
            # Renormalize so the three always sum to 100 (AI sometimes drifts)
            total = h + d + a
            if total <= 0:
                raise ValueError("pct sum is zero")
            h, d = round(h * 100 / total), round(d * 100 / total)
            a = 100 - h - d

            conf = data.get("confidence")
            if conf not in ("High", "Medium", "Low"):
                conf = "Medium"

            reasoning = (data.get("reasoning") or "").strip()
            if len(reasoning) < 10:
                reasoning = f"{match['home']} have the edge here based on recent form and home advantage."

            return {
                "pick":         pick,
                "confidence":   conf,
                "reasoning":    reasoning[:400],
                "home_win_pct": h,
                "draw_pct":     d,
                "away_win_pct": a,
            }
    except Exception as e:
        logger.error(f"AI prediction: {e}")
        return {
            "pick": "home",
            "confidence": "Medium",
            "reasoning": f"{match['home']} have the home advantage and have been in strong recent form. Backing the hosts.",
            "home_win_pct": 45,
            "draw_pct": 28,
            "away_win_pct": 27,
        }


# ── Main: get today's match + AI prediction ───────────────────────────────────

async def get_daily_match() -> dict:
    """
    Returns today's match + AI prediction. Cached per day.
    Guarded by an async lock so concurrent first-requests don't double-generate
    (which would let user A get graded against user B's match).
    """
    today = TODAY()
    if _cache.get("date") == today and _cache.get("ai"):
        return _cache

    async with _gen_lock:
        # Double-checked: another coroutine may have filled the cache while we waited
        if _cache.get("date") == today and _cache.get("ai"):
            return _cache

        matches = await _fetch_upcoming()
        if not matches:
            matches = _fallback_matches()   # never let the list be empty

        PRIORITY = ["Premier League", "La Liga", "Champions League", "Bundesliga", "Serie A", "Ligue 1"]
        match = matches[0]
        for m in matches:
            if m.get("league") in PRIORITY:
                match = m
                break

        ai = await _generate_ai_prediction(match)

        entry = {
            "date":   today,
            "match":  match,
            "ai":     ai,
            "result": None,
        }
        _cache.update(entry)
        _save_cache()
        return entry


def set_result(outcome: str) -> None:
    """Admin sets today's result: 'home'|'draw'|'away'"""
    if outcome not in ("home", "draw", "away"):
        raise ValueError(f"outcome must be home|draw|away, got {outcome!r}")
    _cache["result"] = outcome
    _save_cache()


def get_result() -> str | None:
    if _cache.get("date") == TODAY():
        return _cache.get("result")
    return None


def get_cached_match() -> dict | None:
    if _cache.get("date") == TODAY():
        return _cache
    return None

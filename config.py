"""
config.py — Beat the Model
One match per day. AI picks first. You pick. Result decides who won.
Streak = consecutive days beating the AI.
"""
import os

BOT_TOKEN     = os.environ["BOT_TOKEN"]
ANTHROPIC_KEY = os.environ["ANTHROPIC_API_KEY"]
BOT_USERNAME  = os.environ.get("BOT_USERNAME", "BeatTheModelBot")
RAPIDAPI_KEY  = os.environ.get("RAPIDAPI_KEY", "")

# Channel — unlocked after streak milestone
CHANNEL_URL      = os.environ.get("CHANNEL_URL", "https://t.me/+YOURCHANNEL")
CHANNEL_USERNAME = os.environ.get("CHANNEL_USERNAME", "@BeatTheModelChannel")

# Mini App (Lovable deploy URL)
MINI_APP_URL = os.environ.get("MINI_APP_URL", "https://your-app.lovable.app")

# API
API_SECRET = os.environ.get("API_SECRET", "changeme")
API_PORT   = int(os.environ.get("API_PORT", "8080"))

# Streak milestone to push channel
STREAK_UNLOCK = 3   # after 3 consecutive wins → channel push

# AI
AI_MODEL      = "claude-sonnet-4-20250514"
AI_MAX_TOKENS = 400

# Storage
DB_PATH        = os.environ.get("DB_PATH", "users.json")
MATCH_CACHE    = os.environ.get("MATCH_CACHE", "match_cache.json")

FOOTBALL_API_HOST = "free-api-live-football-data.p.rapidapi.com"

class State:
    NEW       = "new"
    ACTIVE    = "active"    # playing daily
    UNLOCKED  = "unlocked"  # reached streak milestone, got channel

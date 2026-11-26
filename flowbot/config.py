"""Configuration and runtime defaults for Flowbot Paper Trading Engine."""
from __future__ import annotations

import json
import os
from copy import deepcopy
from pathlib import Path

HOME = Path.home()
STATE_DIR = Path(os.environ.get("FLOWBOT_STATE", HOME / ".local/state/flowbot"))
GEX_CLIENT_DIR = Path(os.environ.get("GEX_CLIENT_DIR", HOME / "gex-api-client"))
DISCORD_CLI = Path(os.environ.get("DISCORD_CLI", HOME / ".local/bin/discord-cli"))
PY312 = os.environ.get("FLOWBOT_PY", "python3")
FUTU_PY = Path(os.environ.get("FUTU_PY", HOME / ".venvs/futu-api/bin/python"))

GUILD_ID = os.environ.get("FLOWBOT_GUILD_ID", "YOUR_GUILD_ID")
FLOW_CHANNEL = os.environ.get("FLOWBOT_FLOW_CHANNEL", "YOUR_FLOW_CHANNEL_ID")

# Entry cutoff (US Eastern Time): after this time, alerts are still scored and logged for research, but no new paper positions are opened.
ENTRY_END = "11:30"

DEFAULTS = {
    # ── 1. Hard Alert Filter ──
    "filter": {
        "min_avg_price": 2.0,        # Minimum option contract price ($2.00)
        "min_dte": 2,                # Exclude 0-1 DTE contracts
        "max_dte": 120,
        "min_premium_usd": 200_000,  # Minimum unusual flow alert notional ($200K)
        "session_start": "09:31",
        "session_end": "15:59",
        "max_alert_age_sec": 300,    # Do not chase alerts older than 5 minutes
        "blacklist": ["SPX", "SPXW", "NDX", "VIX", "XSP"],
    },
    # ── 2. Execution Reality Gate ──
    "execution": {
        "max_spread_pct": 0.10,      # (ask - bid) / mid <= 10%
        "max_chase_pct": 0.10,       # Live ask cannot exceed alert avg_price by > 10%
        "require_quote": True,       # Require live bid/ask quote (never fill at alert avg_price)
    },
    # ── 3. Dealer GEX Heatmap Scoring ──
    "heatmap": {
        "enabled": True,
        "gate": "off",               # off (record & score only) | soft (reject if score < min_score)
        "min_score": 0,
        "window_pct": 0.15,
        "near_pct": 0.05,
        "thick_ratio": 0.35,
        "cache_sec": 600,
    },
    # ── 4. Portfolio & Sizing ──
    "portfolio": {
        "starting_cash": 25_000,
        "budget_per_trade": 1_500,   # Max premium per trade
        "max_open": 8,
        "max_new_per_day": 5,
        "one_per_ticker_side": True,
        "entry_end": ENTRY_END,
    },
    # ── 5. Exit & Risk Management ──
    "exit": {
        "hard_stop_pct": -0.20,      # -20% hard stop (requires 2 consecutive quote confirmations)
        "trail_mode": "pp",          # pp = percentage-point giveback | pct = drawdown from peak price
        "trail_activate_pct": 0.50,  # Activate trailing stop at +50% profit
        "trail_giveback_pct": 0.20,  # Exit on 20 percentage-point giveback from peak return
        "trail_floor_pct": 0.30,     # Minimum locked profit (+30%) once trailing is active
        "max_hold_days": 14,
        "exit_dte": 1,               # Force close at <= 1 DTE
        "flat_by": "15:50",          # Intraday flatten time (ET); set to None to allow overnight holds
    },
}


def _merge(base: dict, over: dict) -> dict:
    out = deepcopy(base)
    for k, v in (over or {}).items():
        out[k] = _merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


def load(path: str | os.PathLike | None = None) -> dict:
    p = Path(path) if path else STATE_DIR / "config.json"
    over = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
    return _merge(DEFAULTS, over)

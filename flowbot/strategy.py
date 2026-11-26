"""Pure functional decision layer: Hard alert filter -> Execution reality gate -> Exit rules."""
from __future__ import annotations

from datetime import datetime, date


def hard_filter(a: dict, f: dict, *, now_et: datetime | None = None) -> str | None:
    """Return None if the alert passes, or a rejection reason string logged to decisions.jsonl."""
    if a["ticker"] in f["blacklist"]:
        return "黑名单"
    if a["avg_price"] < f["min_avg_price"]:
        return f'单价<{f["min_avg_price"]}'
    if not f["min_dte"] <= a["dte"] <= f["max_dte"]:
        return f'DTE不在{f["min_dte"]}-{f["max_dte"]}'
    if a["premium_usd"] < f["min_premium_usd"]:
        return f'权利金<{f["min_premium_usd"] / 1e3:.0f}K'
    hhmm = a["ts_et"][11:16]
    if not f["session_start"] <= hhmm <= f["session_end"]:
        return "时段外"
    if now_et is not None:
        age = (now_et - datetime.fromisoformat(a["ts_et"])).total_seconds()
        if age > f["max_alert_age_sec"]:
            return f"告警已过 {age / 60:.0f} 分钟"
    return None


def execution_gate(a: dict, q: dict | None, x: dict) -> tuple[str | None, float | None]:
    """Return (reject_reason, simulated_fill_price). Always fills at live ask, never alert avg_price."""
    if not q or not q.get("ask") or not q.get("bid"):
        return ("无报价", None) if x["require_quote"] else (None, a["avg_price"] * 1.05)
    m = (q["bid"] + q["ask"]) / 2
    if (q["ask"] - q["bid"]) / m > x["max_spread_pct"]:
        return f'价差{(q["ask"] - q["bid"]) / m:.0%}>{x["max_spread_pct"]:.0%}', None
    if q["ask"] > a["avg_price"] * (1 + x["max_chase_pct"]):
        return f'已追高{q["ask"] / a["avg_price"] - 1:+.0%}', None
    return None, q["ask"]


def size(price: float, budget: float) -> int:
    return int(budget // (price * 100))


CONFIRM_LOSS = {"hard_stop"}     # Require consecutive quote breaches for loss exits to filter single-tick spikes


def confirm_exit(pos: dict, why: str | None, need: int = 2) -> str | None:
    """Require `need` consecutive breaches for loss-based exits; reset counter if quote recovers."""
    if why in CONFIRM_LOSS:
        pos["stop_hits"] = pos.get("stop_hits", 0) + 1
        return why if pos["stop_hits"] >= need else None
    pos["stop_hits"] = 0
    return why


def exit_signal(pos: dict, bid: float | None, today: date, e: dict) -> str | None:
    """Evaluate exit conditions using live bid price (realizable exit price)."""
    exp = date.fromisoformat(pos["expiry"])
    if (exp - today).days <= e["exit_dte"]:
        return "dte_exit"
    if (today - date.fromisoformat(pos["opened_at"][:10])).days >= e["max_hold_days"]:
        return "time_exit"
    if bid is None:
        return None
    ret = bid / pos["entry"] - 1
    if ret <= e["hard_stop_pct"]:
        return "hard_stop"
    peak_ret = pos["peak"] / pos["entry"] - 1
    if peak_ret >= e["trail_activate_pct"]:
        if e.get("trail_mode", "pp") == "pp":
            stop = pos["entry"] * (1 + max(peak_ret - e["trail_giveback_pct"], e["trail_floor_pct"]))
        else:
            stop = max(pos["entry"] * (1 + e["trail_floor_pct"]), pos["peak"] * (1 - e["trail_giveback_pct"]))
        if bid <= stop:
            return "trailing_stop"
    return None

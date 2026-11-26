"""ANCHOR state decomposition (Trend / Execution / Permission):
Records orthogonal decision states for post-trade attribution without altering entry rules:
  trend_state  Bullish / Bearish / Balance
  exec_state   WAIT / FAST / CONFIRMED / INVALIDATED
  permission   可执行 (Executable) / 等待回踩 (Wait for pullback) / 剩余空间不足 (Insufficient room to GEX wall)
"""
from __future__ import annotations

from datetime import datetime

from . import heatmap

ANCHOR_VERSION = "v1-2026-10-18"
GO, WAIT_PB, NO_ROOM = "可执行", "等待回踩", "剩余空间不足"

DEFAULTS = {
    "min_room_pct": 0.01,        # Nearest opposing positive GEX wall < 1% away -> insufficient room
    "room_wall_ratio": 0.35,     # Wall threshold = positive node >= 35% of max |GEX| node in window
    "window_pct": 0.15,
    "late_minutes": 90,          # <= 1 hold day remaining and < 90 min to close -> insufficient time
}

GATES = (("单价<", "单价太低"), ("权利金<", "权利金太小"), ("DTE", "到期天数不符"), ("告警已过", "告警已过期"),
         ("时段外", "时段外"), ("黑名单", "黑名单"), ("同合约", "同合约已做过"), ("价差", "价差太宽"), ("已追高", "已追高"),
         ("无报价", "无报价"), ("持仓已满", "持仓已满"), ("今日开仓数", "今日开仓数已满"), ("同标的", "同标的同方向已有仓"),
         ("超单笔预算", "单张超预算"), ("现金不足", "现金不足"), ("score", "heatmap 分数低"))


def gate_name(reason: str) -> str:
    return next((name for pre, name in GATES if pre in reason), reason)


def _dir(right_or_dir: str | None) -> str | None:
    return {"C": "Bullish", "P": "Bearish", "BULLISH": "Bullish", "BEARISH": "Bearish"}.get(right_or_dir or "")


def _pack(trend, exec_state, permission, trade_dir, wait_reason=None, **extra) -> dict:
    return {"anchor_version": ANCHOR_VERSION, "trend_state": trend, "exec_state": exec_state, "permission": permission,
            "trade_dir": trade_dir, "aligned": bool(trend and trade_dir and trend == trade_dir),
            "wait_reason": wait_reason if exec_state == "WAIT" else None, **extra}


def daily_trend(style: dict | None) -> str | None:
    if not style or not style.get("ok"):
        return None
    r5, dev = style["ret5d"], style["sma20_dev"]
    if r5 > 0 and dev > 0:
        return "Bullish"
    if r5 < 0 and dev < 0:
        return "Bearish"
    return "Balance"


def remaining(snap: dict | None, right: str, dte: int, now_et: datetime, ex: dict, a: dict = DEFAULTS,
              expiry: str | None = None) -> dict:
    """Evaluate remaining spatial room to the nearest positive GEX wall and remaining holding time."""
    close = now_et.replace(hour=16, minute=0, second=0, microsecond=0)
    minutes_left = max(0, int((close - now_et).total_seconds() // 60))
    hold_days = max(0, min(ex["max_hold_days"], dte - ex["exit_dte"]))
    out = {"minutes_left": minutes_left, "hold_days_left": hold_days, "target": None, "room_pct": None, "ok": True, "why": None}
    spot = (snap or {}).get("spot")
    if spot:
        agg = heatmap.per_strike(snap.get("cells") or [], expiry) or heatmap.per_strike(snap.get("cells") or [], None)
        win = {k: v for k, v in agg.items() if abs(k / spot - 1) <= a["window_pct"]}
        top = max((abs(v) for v in win.values()), default=0.0)
        up = right == "C"
        walls = [k for k, v in win.items() if v > 0 and v >= a["room_wall_ratio"] * top and (k > spot if up else k < spot)]
        if walls:
            tgt = min(walls) if up else max(walls)
            out["target"], out["room_pct"] = tgt, round(abs(tgt / spot - 1), 4)
    if out["room_pct"] is not None and out["room_pct"] < a["min_room_pct"]:
        out["ok"], out["why"] = False, f"前方正墙 {out['target']:g} 只剩 {out['room_pct']:.2%}"
    elif hold_days <= 1 and minutes_left < a["late_minutes"]:
        out["ok"], out["why"] = False, f"只剩 {hold_days} 个持有日且离收盘 {minutes_left} 分钟"
    return out


def flow_state(row: dict, right: str) -> dict:
    """Map an evaluated decision row into ANCHOR (trend_state, exec_state, permission)."""
    trade_dir = _dir(right)
    if row["stage"] == "filter":
        return _pack(None, "INVALIDATED", None, trade_dir)
    trend = daily_trend(row.get("style"))
    rem = row.get("remaining") or {}
    room_ok = rem.get("ok", True)
    if row["stage"] == "filled":
        return _pack(trend, "CONFIRMED", GO if room_ok else NO_ROOM, trade_dir)
    why = gate_name(row.get("reason") or "")
    if row["stage"] == "portfolio":
        return _pack(trend, "WAIT", GO if room_ok else NO_ROOM, trade_dir, f"仓位：{why}")
    return _pack(trend, "WAIT", WAIT_PB if room_ok else NO_ROOM, trade_dir, why)

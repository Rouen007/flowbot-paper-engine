"""Dealer GEX Heatmap snapshot fetching, frame-aligned caching, and feature scoring."""
from __future__ import annotations

import json
import sys
import time
from datetime import datetime
from zoneinfo import ZoneInfo
from pathlib import Path

from . import config

HM_FETCH_VERSION = "f2-2026-10-27"
FRAME_SEC, GRACE_SEC, RETRY_SEC, LIVE_SEC = 300, 10, 60, 1200


def gen_ts(generated_at: str | None) -> float | None:
    if not generated_at:
        return None
    try:
        return datetime.fromisoformat(generated_at.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def next_due(generated_at: str | None, now_ts: float) -> float | None:
    """Compute timestamp when the next 5-minute GEX snapshot frame is expected to be available."""
    g = gen_ts(generated_at)
    if g is None or now_ts - g > LIVE_SEC:
        return None
    return g + 2 * FRAME_SEC + GRACE_SEC


def fetch_snapshot(ticker: str, cache_dir: Path, cache_sec: int = 600) -> dict:
    cache_dir.mkdir(parents=True, exist_ok=True)
    p = cache_dir / f"{ticker}.json"
    if p.exists():
        now, age = time.time(), time.time() - p.stat().st_mtime
        try:
            cached = json.loads(p.read_text())
        except ValueError:
            cached = None
        if cached is not None:
            due = next_due(cached.get("generated_at"), now)
            fresh = (now < due or age < RETRY_SEC) if due is not None else age < cache_sec
            if fresh:
                return cached
    sys.path.insert(0, str(config.GEX_CLIENT_DIR))
    import yhs_client  # Pluggable GEX API client
    raw = yhs_client.Client().get(f"/v1/derived/heatmap/{ticker}/snapshot")
    data = raw.get("data", raw)
    snap = {"ticker": ticker, "spot": data.get("spot_usd"), "generated_at": data.get("generated_at"),
            "cells": [{"strike": c.get("strike_usd"), "expiration": c.get("expiration"),
                       "gex": c.get("net_dealer_gex_usd")} for c in data.get("cells") or []]}
    p.write_text(json.dumps(snap))
    now_str = datetime.now(ZoneInfo("America/New_York")).strftime("%Y-%m-%d/%H%M%S")
    arch = config.STATE_DIR / "hm_snapshots" / f"{now_str.split('/')[0]}"
    arch.mkdir(parents=True, exist_ok=True)
    (arch / f"{ticker}_{now_str.split('/')[1]}.json").write_text(json.dumps(snap))
    return snap


MAX_LAG_MIN = 13
STALE_VERSION = "g2-2026-10-27"


def lag_min(generated_at: str | None, now_ts: float) -> float | None:
    if not generated_at:
        return None
    try:
        return (now_ts - datetime.fromisoformat(generated_at.replace("Z", "+00:00")).timestamp()) / 60
    except ValueError:
        return None


def stale(generated_at: str | None, now_ts: float, max_min: float = MAX_LAG_MIN) -> str | None:
    lag = lag_min(generated_at, now_ts)
    if lag is None:
        return "heatmap 没有生成时间，不开仓"
    return f"heatmap 延迟 {lag:.0f} 分钟（>{max_min:g}），不开仓" if lag > max_min else None


def per_strike(cells: list[dict], max_expiry: str | None) -> dict[float, float]:
    agg: dict[float, float] = {}
    for c in cells:
        if c.get("strike") is None or c.get("gex") is None:
            continue
        if max_expiry and c.get("expiration") and c["expiration"] > max_expiry:
            continue
        agg[float(c["strike"])] = agg.get(float(c["strike"]), 0.0) + float(c["gex"])
    return agg


def features(snap: dict, *, right: str, strike: float, expiry: str, spot: float | None = None,
             window_pct=0.25, thick_ratio=0.40, **_) -> dict:
    """Extract GEX structural features and directional alignment score for an option contract."""
    from .hm_labels import label
    spot = spot or snap.get("spot")
    if not spot:
        return {"ok": False, "reason": "无现价"}
    agg = per_strike(snap.get("cells") or [], expiry) or per_strike(snap.get("cells") or [], None)
    lab = label(agg, spot, right, strike, win=window_pct, target="wall", thick=thick_ratio) if agg else None
    if not lab:
        return {"ok": False, "reason": "窗口内无节点"}
    up = right == "C"
    ahead = (lab["side"] == "上") == up
    score = (1 if lab["path"] == "薄" else 0) + (1 if ahead and lab["sign"] == "-" else 0) \
        - (1 if lab["structure"] == ("悬崖" if up else "跳板") else 0)
    la = label(per_strike(snap.get("cells") or [], None), spot, right, strike, win=window_pct, target="wall", thick=thick_ratio)
    return {"ok": True, "spot": spot, "structure": lab["structure"],
            "dominant": {"strike": lab["dom_strike"], "sign": lab["sign"], "side": lab["side"], "ahead": ahead},
            "path_ratio": round(lab["path_ratio"], 3), "path": "路径" + lab["path"], "score": score,
            "label": f"GEX {lab['structure']}结构 | 主导墙{lab['sign']}{lab['side']} | 路径{lab['path']}",
            "label_all": None if not la else f"GEX {la['structure']}结构 | 主导墙{la['sign']}{la['side']} | 路径{la['path']}"}

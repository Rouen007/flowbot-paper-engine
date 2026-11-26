"""Dealer GEX Heatmap structural classification:
Computes 3 dimensions around spot price:
  1. GEX Structure (跳板 Springboard / 悬崖 Cliff / 无序 Unordered)
  2. Dominant Wall sign & side (+ / - and 上 Above / 下 Below)
  3. Path density between spot and target/wall (厚 Thick / 薄 Thin)
"""
from __future__ import annotations

from datetime import date


def aggregate(frames: dict, expiry: str, scope: str) -> tuple[dict[float, float], float | None]:
    """scope: own=contract expiry only; le=contract expiry and earlier; week=within 7 days of nearest expiry; all=all expiries."""
    live = {e: f for e, f in frames.items() if isinstance(f, dict) and f.get("cells")}
    if not live:
        return {}, None
    spot = next(iter(live.values())).get("spot_usd")
    if scope == "own":
        use = [expiry] if expiry in live else []
    elif scope == "le":
        use = [e for e in live if e <= expiry]
    elif scope == "week":
        first = min(live)
        use = [e for e in live if (date.fromisoformat(e) - date.fromisoformat(first)).days <= 7]
    else:
        use = list(live)
    agg: dict[float, float] = {}
    for e in use:
        for c in live[e]["cells"]:
            agg[float(c["strike_usd"])] = agg.get(float(c["strike_usd"]), 0.0) + float(c["net_dealer_gex_usd"])
    return agg, spot


def label(agg: dict, spot: float, right: str, strike: float, *, win: float, target: str, thick: float,
          spring: float = 0.025) -> dict | None:
    nodes = {k: v for k, v in agg.items() if win >= 1 or abs(k / spot - 1) <= win}
    if not nodes or not spot:
        return None
    dom_k, dom_v = max(nodes.items(), key=lambda kv: abs(kv[1]))
    up = right == "C"
    if target == "strike":
        tgt = strike
    elif target == "wall":
        tgt = dom_k
    else:   # fixed 5%
        tgt = spot * (1.05 if up else 0.95)
    lo, hi = sorted((spot, tgt))
    total = sum(abs(v) for v in nodes.values())
    path = sum(abs(v) for k, v in nodes.items() if lo < k <= hi) / total if total else 0
    pos = max((k for k, v in nodes.items() if v > 0), key=lambda k: nodes[k], default=None)
    neg = min((k for k, v in nodes.items() if v < 0), key=lambda k: nodes[k], default=None)
    structure = "无序"
    if pos is not None and neg is not None and abs(spot / pos - 1) <= spring:
        if pos < neg and spot >= pos:
            structure = "跳板"
        elif pos > neg and spot <= pos:
            structure = "悬崖"
    return {"structure": structure, "sign": "+" if dom_v > 0 else "-", "side": "上" if dom_k > spot else "下",
            "path": "厚" if path >= thick else "薄", "path_ratio": path, "dom_strike": dom_k, "spot": spot}

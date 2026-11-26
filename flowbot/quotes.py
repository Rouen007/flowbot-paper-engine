"""Read-only quote adapters (strictly read-only; zero order placement or modification methods).
Supports OCC/Futu option symbol formatting, quote freshness enforcement, and Futu OpenD local snapshot queries.
"""
from __future__ import annotations

import json
import re
import socket
import subprocess
import tempfile
from pathlib import Path

from . import config

_WORKER = r'''
import json, sys
from futu import OpenQuoteContext, RET_OK
codes = json.load(open(sys.argv[1])); out = {"ok": False, "q": {}, "err": []}
ctx = OpenQuoteContext(host="127.0.0.1", port=11111)
try:
    for i in range(0, len(codes), 300):
        ret, s = ctx.get_market_snapshot(codes[i:i+300])
        if ret != RET_OK:
            out["err"].append(str(s)[:200]); continue
        for _, r in s.iterrows():
            f = lambda k: (None if r.get(k) != r.get(k) else float(r.get(k)))
            out["q"][r["code"]] = {"bid": f("bid_price"), "ask": f("ask_price"), "last": f("last_price"),
                                   "avg_price": f("avg_price"),
                                   "open": f("open_price"), "prev_close": f("prev_close_price"),
                                   "volume_ratio": f("volume_ratio"),
                                   "last_trade_at": str(r.get("update_time"))}
    out["ok"] = True
finally:
    ctx.close()
json.dump(out, open(sys.argv[2], "w"))
'''


def option_code(ticker: str, right: str, strike: float, expiry: str) -> str:
    return f"US.{ticker}{expiry[2:4]}{expiry[5:7]}{expiry[8:10]}{right}{int(round(strike * 1000))}"


OPT = re.compile(r"US\.([A-Z]+?)(\d{6})([CP])(\d+)$")
STALE_SEC = 300


def occ(code: str) -> str | None:
    """Convert US.SPXW261021P7715000 -> SPXW261021P07715000 (standard 8-digit OCC strike format)."""
    m = OPT.match(code)
    if not m:
        return None
    tk, ymd, right, k = m.groups()
    return f"{tk}{ymd}{right}{int(k):08d}"


def snapshot(codes: list[str], timeout: int = 60) -> dict[str, dict]:
    """Query live read-only quotes via local Futu OpenD (127.0.0.1:11111)."""
    return _futu_snapshot(codes, timeout)


def _futu_snapshot(codes: list[str], timeout: int = 60) -> dict[str, dict]:
    codes = sorted(set(codes))
    if not codes:
        return {}
    if not config.FUTU_PY.exists():
        raise RuntimeError("Futu venv not found")
    try:
        socket.create_connection(("127.0.0.1", 11111), timeout=1).close()
    except OSError:
        raise RuntimeError("Futu OpenD is not running on 127.0.0.1:11111") from None
    with tempfile.TemporaryDirectory() as tmp:
        rq, out = Path(tmp) / "rq.json", Path(tmp) / "out.json"
        rq.write_text(json.dumps(codes))
        subprocess.run([str(config.FUTU_PY), "-c", _WORKER, str(rq), str(out)], capture_output=True, timeout=timeout)
        if not out.exists():
            raise RuntimeError("Futu OpenD quote worker failed")
        data = json.loads(out.read_text())
    if not data.get("ok"):
        raise RuntimeError(f"Futu quote error: {data.get('err')}")
    return data["q"]


def mid(q: dict | None) -> float | None:
    if not q or not q.get("bid") or not q.get("ask"):
        return None
    return (q["bid"] + q["ask"]) / 2


def spread_pct(q: dict | None) -> float | None:
    m = mid(q)
    return (q["ask"] - q["bid"]) / m if m else None

"""Unusual options flow alert ingestion & parser.
Parses standard 2-line flow alert messages (e.g. 'ARM 277.5 C 2026-10-02\\n$331K AVG$11.88 14DTE')
from local SQLite gateway caches or JSON dumps.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from . import config

ET = ZoneInfo("America/New_York")
LINE1 = re.compile(r"^\s*([A-Z][A-Z.]{0,5})\s+([\d.]+)\s+([CP])\s+(\d{4}-\d{2}-\d{2})")
LINE2 = re.compile(r"\$([\d.]+)\s*([KMB]?)\s+AVG\s*\$([\d.]+)\s+(\d+)\s*DTE", re.I)
MULT = {"": 1, "K": 1e3, "M": 1e6, "B": 1e9}


def parse_message(m: dict) -> list[dict]:
    texts = [m.get("content") or ""] + [e.get("description") or "" for e in m.get("embeds") or []]
    out = []
    for i, text in enumerate(t for t in texts if t.strip()):
        a, b = LINE1.search(text), LINE2.search(text)
        if not (a and b):
            continue
        ticker, strike, right, expiry = a.group(1), float(a.group(2)), a.group(3), a.group(4)
        ts = datetime.fromisoformat(m["timestamp"])
        out.append({
            "event_id": f'{m["id"]}:{i}',
            "message_id": m["id"],
            "ts_utc": ts.astimezone(timezone.utc).isoformat(),
            "ts_et": ts.astimezone(ET).isoformat(),
            "ticker": ticker, "right": right, "strike": strike, "expiry": expiry,
            "premium_usd": float(b.group(1)) * MULT[b.group(2).upper()],
            "avg_price": float(b.group(3)),
            "dte": int(b.group(4)),
        })
    return out


def contract_key(a: dict) -> str:
    return f'{a["ticker"]}|{a["right"]}|{a["strike"]:g}|{a["expiry"]}'


LOOKBACK_MIN = 60


def ingest(state_dir: Path, *, now: datetime | None = None, max_hours: float = 24.0, read=None) -> list[dict]:
    """Incrementally ingest new alerts from a message reader function and append to alerts.jsonl."""
    now = now or datetime.now(timezone.utc)
    wm_path = state_dir / "feed_watermark.json"
    wm = json.loads(wm_path.read_text()) if wm_path.exists() else {}
    last = datetime.fromisoformat(wm["last_ts_utc"]) if wm.get("last_ts_utc") else None
    start = now - timedelta(hours=max_hours) if last is None else min(last, now - timedelta(minutes=LOOKBACK_MIN))
    msgs = read(config.FLOW_CHANNEL, start) if read else []
    seen = set(wm.get("recent_ids", []))
    new = []
    for m in sorted(msgs, key=lambda x: x["timestamp"]):
        for a in parse_message(m):
            if a["event_id"] not in seen:
                new.append(a)
                seen.add(a["event_id"])
    if new:
        with (state_dir / "alerts.jsonl").open("a", encoding="utf-8") as f:
            for a in new:
                f.write(json.dumps(a, ensure_ascii=False) + "\n")
    latest = max([a["ts_utc"] for a in new] + ([wm["last_ts_utc"]] if wm.get("last_ts_utc") else []), default=None)
    wm_path.write_text(json.dumps({"last_ts_utc": latest, "recent_ids": sorted(seen)[-3000:],
                                   "last_run_utc": now.isoformat(), "read": len(msgs)}))
    return new

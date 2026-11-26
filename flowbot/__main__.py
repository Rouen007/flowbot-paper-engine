"""Flowbot CLI entry point (strictly paper trading; no live broker order execution).

Usage:
  python3 -m flowbot run-once [--force]      Run one ingestion, decision, and mark-to-market cycle
  python3 -m flowbot loop --interval 90      Continuous intraday loop
  python3 -m flowbot report                  Print portfolio summary, open/closed positions, and gate attribution
  python3 -m flowbot replay MSGS.json        Offline backtest/replay of hard alert filters on historical messages
"""
from __future__ import annotations

import argparse
import collections
import json
import statistics as st
import time
from pathlib import Path

from . import config, engine, feed, strategy
from .paper import Ledger


def _jsonl(p: Path) -> list[dict]:
    return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()] if p.exists() else []


def _brief(r: dict) -> str:
    out = [f'{r["now_et"]}  RTH={r["rth"]}  NewAlerts={r["new_alerts"]}  Open={r["open"]}  Cash=${r["cash"]:,.0f}']
    for d in r["decisions"]:
        if d["action"] == "OPEN":
            hm = (d.get("heatmap") or {}).get("label") or "no-heatmap"
            out.append(f'  OPEN  {d["key"]} {d["qty"]}x @ {d["price"]}  (Alert AVG {d["avg"]}, ${d["premium"] / 1e3:.0f}K) | {hm}')
        elif d["stage"] != "filter":
            out.append(f'  skip  {d["key"]}  [{d["stage"]}] {d["reason"]}')
    nf = collections.Counter(d["reason"] for d in r["decisions"] if d["stage"] == "filter")
    if nf:
        out.append("  Filtered out: " + ", ".join(f"{k}×{v}" for k, v in nf.most_common()))
    for c in r["closed"]:
        out.append(f'  CLOSE {c["key"]} @ {c["exit"]}  {c["ret"]:+.1%}  ${c["pnl"]:+,.0f}  {c["reason"]}')
    return "\n".join(out)


def cmd_report(cfg: dict, sd: Path):
    lg = Ledger(sd, cfg["portfolio"]["starting_cash"])
    eq = lg.equity()
    print(f'Equity (at last bid) ${eq:,.0f}  Start ${lg.d["starting_cash"]:,.0f}  ({eq / lg.d["starting_cash"] - 1:+.1%})  Cash ${lg.d["cash"]:,.0f}')
    for p in lg.open:
        print(f'  OPEN {p["key"]} {p["qty"]}x  entry {p["entry"]}  mark {p["last_mark"]}  peak {p["peak"]}  {p["last_mark"] / p["entry"] - 1:+.1%} | {p.get("heatmap") or ""}')
    c = lg.d["closed"]
    if c:
        w = [x for x in c if x["ret"] > 0]
        print(f'Closed {len(c)} trades  WinRate {len(w) / len(c):.0%}  Total PnL ${sum(x["pnl"] for x in c):+,.0f}  '
              f'AvgWin {st.mean(x["ret"] for x in w) if w else 0:+.0%}  AvgLoss {st.mean(x["ret"] for x in c if x["ret"] <= 0) if len(w) < len(c) else 0:+.0%}')
        print("  Exit reasons:", dict(collections.Counter(x["reason"] for x in c)))
    d = _jsonl(sd / "decisions.jsonl")
    if d:
        print(f'Decisions ({len(d)}):', dict(collections.Counter(x["stage"] for x in d)))
        print("  Top rejection reasons:", collections.Counter(x["reason"] for x in d if x["action"] == "REJECT").most_common(8))


def cmd_replay(cfg: dict, msgs_path: str):
    """Offline replay of hard alert filters on historical message dumps."""
    msgs = json.loads(Path(msgs_path).read_text(encoding="utf-8"))
    alerts = sorted((a for m in msgs for a in feed.parse_message(m)), key=lambda a: a["ts_et"])
    seen, passed, reasons = set(), [], collections.Counter()
    for a in alerts:
        k = feed.contract_key(a)
        if k in seen:
            reasons["同合约重复"] += 1
            continue
        seen.add(k)
        why = strategy.hard_filter(a, cfg["filter"])
        (reasons.update([why]) if why else passed.append(a))
    if alerts:
        print(f"Alerts {len(alerts)} -> Passed hard filter {len(passed)} (Window {alerts[0]['ts_et'][:10]} -> {alerts[-1]['ts_et'][:10]})")
    else:
        print("No valid alerts found in file.")
    print("  Rejections:", reasons.most_common())


def main(argv=None):
    ap = argparse.ArgumentParser(prog="flowbot")
    ap.add_argument("--config")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r1 = sub.add_parser("run-once")
    r1.add_argument("--force", action="store_true", help="Run evaluation outside RTH (for debugging)")
    lp = sub.add_parser("loop")
    lp.add_argument("--interval", type=int, default=90)
    sub.add_parser("report")
    rp = sub.add_parser("replay")
    rp.add_argument("msgs")
    args = ap.parse_args(argv)
    cfg = config.load(args.config)
    sd = config.STATE_DIR

    if args.cmd == "run-once":
        print(_brief(engine.run_once(cfg, sd, force=args.force)))
    elif args.cmd == "report":
        cmd_report(cfg, sd)
    elif args.cmd == "replay":
        cmd_replay(cfg, args.msgs)
    elif args.cmd == "loop":
        interval = max(60, args.interval)
        while True:
            print(_brief(engine.run_once(cfg, sd)), flush=True)
            time.sleep(interval)


if __name__ == "__main__":
    main()

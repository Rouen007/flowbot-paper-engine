import json
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from flowbot import config, engine, f1_shadow, feed, heatmap, market_days as md, strategy, ta
from flowbot.paper import Ledger

ET = ZoneInfo("America/New_York")
CFG = config._merge(config.DEFAULTS, {"portfolio": {"entry_end": "16:00"}})


def msg(desc, ts="2026-10-15T14:00:00+00:00", mid="1"):
    return {"id": mid, "timestamp": ts, "content": "", "embeds": [{"description": desc}]}


def alert(**kw):
    a = {"event_id": "e1", "ticker": "MU", "right": "C", "strike": 935.0, "expiry": "2026-10-19", "dte": 4,
         "premium_usd": 1.7e6, "avg_price": 12.45, "ts_et": "2026-10-15T11:44:30-04:00"}
    a.update(kw)
    return a


class FeedTest(unittest.TestCase):
    def test_parse_flow_embed(self):
        a = feed.parse_message(msg("ARM 277.5 C 2026-10-02\n$331K AVG$11.88 14DTE"))[0]
        self.assertEqual((a["ticker"], a["strike"], a["right"], a["expiry"]), ("ARM", 277.5, "C", "2026-10-02"))
        self.assertEqual((a["premium_usd"], a["avg_price"], a["dte"]), (331000, 11.88, 14))
        self.assertEqual(a["ts_et"][11:16], "10:00")

    def test_single_letter_ticker_and_millions(self):
        a = feed.parse_message(msg("C 110 C 2026-12-18\n$1.5M AVG$14.95 64DTE"))[0]
        self.assertEqual((a["ticker"], a["premium_usd"]), ("C", 1.5e6))

    def test_chatter_ignored(self):
        self.assertEqual(feed.parse_message(msg("55M了")), [])


class FilterTest(unittest.TestCase):
    f = CFG["filter"]

    def test_valid_trade_passes(self):
        self.assertIsNone(strategy.hard_filter(alert(), self.f))

    def test_rejections(self):
        self.assertIn("单价", strategy.hard_filter(alert(avg_price=1.5), self.f))
        self.assertIn("DTE", strategy.hard_filter(alert(dte=1), self.f))
        self.assertIn("权利金", strategy.hard_filter(alert(premium_usd=150e3), self.f))
        self.assertEqual(strategy.hard_filter(alert(ticker="SPXW"), self.f), "黑名单")
        self.assertEqual(strategy.hard_filter(alert(ts_et="2026-10-15T16:00:30-04:00"), self.f), "时段外")

    def test_stale_alert(self):
        now = datetime(2026, 10, 15, 11, 55, tzinfo=ET)
        self.assertIn("已过", strategy.hard_filter(alert(), self.f, now_et=now))


class ExecutionTest(unittest.TestCase):
    x = CFG["execution"]

    def test_fill_at_ask_not_alert_avg(self):
        self.assertEqual(strategy.execution_gate(alert(), {"bid": 12.3, "ask": 12.6}, self.x), (None, 12.6))

    def test_wide_spread_and_chase(self):
        self.assertIn("价差", strategy.execution_gate(alert(), {"bid": 11.0, "ask": 13.0}, self.x)[0])
        self.assertIn("追高", strategy.execution_gate(alert(), {"bid": 14.2, "ask": 14.4}, self.x)[0])
        self.assertEqual(strategy.execution_gate(alert(), None, self.x)[0], "无报价")


class ExitTest(unittest.TestCase):
    e = CFG["exit"]

    def pos(self, **kw):
        p = {"entry": 10.0, "peak": 10.0, "expiry": "2026-11-20", "opened_at": "2026-10-15T10:00:00-04:00"}
        p.update(kw)
        return p

    def test_hard_stop(self):
        self.assertEqual(strategy.exit_signal(self.pos(), 7.9, date(2026, 10, 16), self.e), "hard_stop")
        self.assertIsNone(strategy.exit_signal(self.pos(), 8.1, date(2026, 10, 16), self.e))

    def test_trailing_50_20(self):
        d = date(2026, 10, 16)
        self.assertIsNone(strategy.exit_signal(self.pos(peak=14.5), 11.0, d, self.e))
        self.assertIsNone(strategy.exit_signal(self.pos(peak=15.5), 13.6, d, self.e))
        self.assertEqual(strategy.exit_signal(self.pos(peak=15.5), 13.4, d, self.e), "trailing_stop")
        self.assertEqual(strategy.exit_signal(self.pos(peak=30.0), 27.9, d, self.e), "trailing_stop")
        self.assertIsNone(strategy.exit_signal(self.pos(peak=30.0), 28.5, d, self.e))

    def test_trailing_pct_mode(self):
        e = {**self.e, "trail_mode": "pct", "trail_activate_pct": 0.40}
        d = date(2026, 10, 16)
        self.assertEqual(strategy.exit_signal(self.pos(peak=30.0), 23.9, d, e), "trailing_stop")
        self.assertIsNone(strategy.exit_signal(self.pos(peak=30.0), 24.5, d, e))

    def test_time_and_dte_exit(self):
        self.assertEqual(strategy.exit_signal(self.pos(), 10, date(2026, 10, 29), self.e), "time_exit")
        self.assertEqual(strategy.exit_signal(self.pos(expiry="2026-10-17"), 10, date(2026, 10, 16), self.e), "dte_exit")


class HeatmapTest(unittest.TestCase):
    def snap(self, cells, spot=100.0):
        return {"spot": spot, "cells": [{"strike": k, "expiration": "2026-10-23", "gex": g} for k, g in cells]}

    def test_springboard_and_wall(self):
        f = heatmap.features(self.snap([(98, 5e6), (104, -2e6), (110, 3e5)]), right="C", strike=105, expiry="2026-10-23")
        self.assertEqual((f["structure"], f["dominant"]["sign"], f["dominant"]["side"]), ("跳板", "+", "下"))
        self.assertEqual(f["label"], "GEX 跳板结构 | 主导墙+下 | 路径薄")

    def test_cliff_penalises_calls(self):
        f = heatmap.features(self.snap([(102, 5e6), (96, -3e6)]), right="C", strike=105, expiry="2026-10-23")
        self.assertEqual(f["structure"], "悬崖")
        self.assertLess(f["score"], 1)

    def test_thick_path_to_negative_wall(self):
        f = heatmap.features(self.snap([(103, -6e6), (102, 3e6), (90, 1e6)]), right="C", strike=110, expiry="2026-10-23")
        self.assertEqual((f["dominant"]["sign"], f["dominant"]["side"], f["path"]), ("-", "上", "路径厚"))


BARS = [{"date": f"2026-09-{d:02d}", "c": 1000.0} for d in range(1, 21)] + \
       [{"date": f"2026-10-{d:02d}", "c": c} for d, c in zip((8, 9, 12, 13, 14), (980, 960, 940, 925, 910))]
HM = {"spot": 931.0, "cells": [{"strike": 900, "expiration": "2026-10-19", "gex": 5e7}]}


class EngineTest(unittest.TestCase):
    def test_after_cutoff_alert_is_scored_but_not_opened(self):
        with tempfile.TemporaryDirectory() as tmp:
            sd = Path(tmp)
            lg = Ledger(sd, 25_000)
            now = datetime(2026, 10, 15, 11, 45, tzinfo=ET)
            out = engine.evaluate([alert()], config.DEFAULTS, lg, sd, now,
                                  quote_fn=lambda codes: {c: {"bid": 12.4, "ask": 12.6} for c in codes},
                                  heatmap_fn=lambda tk: HM, bars_fn=lambda tk: BARS)
            self.assertEqual((out[0]["action"], out[0]["stage"]), ("REJECT", "portfolio"))
            self.assertIn("只学习", out[0]["reason"])
            self.assertTrue(out[0]["heatmap"]["ok"])
            self.assertEqual(lg.open, [])

    def test_evaluate_and_mark_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            sd = Path(tmp)
            lg = Ledger(sd, 25_000)
            now = datetime(2026, 10, 15, 11, 45, tzinfo=ET)
            out = engine.evaluate([alert(), alert(event_id="e2", avg_price=1.0)], CFG, lg, sd, now,
                                  quote_fn=lambda codes: {c: {"bid": 12.4, "ask": 12.6} for c in codes},
                                  heatmap_fn=lambda tk: HM, bars_fn=lambda tk: BARS)
            self.assertEqual([o["action"] for o in out], ["OPEN", "REJECT"])
            self.assertEqual(out[0]["style"]["score"], 2)
            self.assertEqual(lg.open[0]["qty"], 1)
            q = lambda codes: {c: {"bid": 9.5, "ask": 9.7} for c in codes}
            self.assertEqual(engine.mark(CFG, lg, now, quote_fn=q), [])
            closed = engine.mark(CFG, lg, now, quote_fn=q)
            self.assertEqual(closed[0]["reason"], "hard_stop")
            self.assertAlmostEqual(lg.d["cash"], 25_000 - 1260 + 950)

    def test_f1_shadow_capacity_tracking(self):
        with tempfile.TemporaryDirectory() as tmp:
            sd = Path(tmp)
            lg = Ledger(sd, 25_000)
            now = datetime(2026, 10, 15, 11, 0, tzinfo=ET)
            cfg1 = config._merge(config.DEFAULTS, {"portfolio": {"entry_end": "16:00", "max_new_per_day": 1}})
            out = engine.evaluate([alert(), alert(event_id="e2", ticker="NVDA", strike=180.0)], cfg1, lg, sd, now,
                                  quote_fn=lambda codes: {c: {"bid": 12.2, "ask": 12.3} for c in codes},
                                  heatmap_fn=lambda tk: HM, bars_fn=lambda tk: BARS)
            self.assertEqual([o["action"] for o in out], ["OPEN", "REJECT"])
            sh = json.loads((sd / "f1_shadow" / "ledger.json").read_text())
            self.assertEqual([p["ticker"] for p in sh["open"]], ["NVDA"])

    def test_market_days_and_eod_flat(self):
        self.assertFalse(md.is_trading_day(date(2026, 11, 26)))
        self.assertTrue(engine.in_rth(datetime(2026, 11, 27, 12, 59, tzinfo=ET)))
        self.assertFalse(engine.in_rth(datetime(2026, 11, 27, 13, 0, tzinfo=ET)))


if __name__ == "__main__":
    unittest.main()

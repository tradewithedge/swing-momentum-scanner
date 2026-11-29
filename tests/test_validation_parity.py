"""Golden outputs recorded from the accepted scanner before extracting its engine."""
import json
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pandas as pd
import exchange_calendars as xcals
from test_candidate_lifecycle import scanner_functions

DAY = "2026-11-27"
CUTOFF = "2026-11-27T21:00:00Z"
GOLDEN = Path(__file__).parent / "fixtures" / "p2g1" / "baseline.json"


def frames():
    dates = xcals.get_calendar("XNYS").sessions_in_range("2025-11-01", DAY)
    result = {}
    for n, ticker in enumerate(("SPY", "QQQ", "IWM", "^VIX", "UP", "DOWN", "FLAT")):
        i = np.arange(len(dates))
        slope = (0.09, 0.11, 0.07, 0, 0.25, -0.21, 0)[n]
        close = (18 if ticker == "^VIX" else 100) + i * slope + np.sin(i / 2)
        result[ticker] = pd.DataFrame(dict(Date=dates, Open=close, High=close+1, Low=close-1,
                                           Close=close, Volume=1000000 + i*100))
    return result


def live_outputs():
    app = scanner_functions()
    bars = frames()
    with patch.dict(app, {"_now_new_york": lambda now=None: pd.Timestamp(CUTOFF).tz_convert("America/New_York"),
                          "download_one": lambda ticker, period: bars[ticker]}):
        regime = app["market_regime"].__wrapped__()
        app["regime"] = regime
        records = [app["compute_record"](t, t, "fixture", bars[t]) for t in ("UP","DOWN","FLAT")]
        ranked = app["build_ranked_master"](pd.DataFrame(records))
    return {"regime": json.loads(json.dumps(regime)), "signals": json.loads(
        ranked.to_json(orient="records", date_format="iso", double_precision=12))}


class ScannerParity(unittest.TestCase):
    def test_live_characterization(self):
        self.assertEqual(live_outputs(), json.loads(GOLDEN.read_text()))

    def test_offline_engine_matches_accepted_scanner(self):
        from scanner_core import calculate_record, calculate_regime, classify_confidence, rank_records
        bars = frames()
        regime = calculate_regime(bars)
        confidence = classify_confidence(True, "", True, "", [], "exchange_calendars/XNYS")
        records = [calculate_record(t, t, "fixture", bars[t], confidence) for t in ("UP","DOWN","FLAT")]
        ranked = rank_records(pd.DataFrame(records), bars["SPY"], regime)
        expected = json.loads(GOLDEN.read_text())
        self.assertEqual(json.loads(json.dumps(regime)), expected["regime"])
        self.assertEqual(json.loads(ranked.to_json(orient="records", date_format="iso", double_precision=12)),
                         expected["signals"])

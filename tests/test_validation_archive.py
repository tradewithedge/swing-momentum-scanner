import copy
import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pandas as pd
from test_validation_parity import CUTOFF, DAY, GOLDEN, frames
from validation_data import _calculate, canonical, replay, xcals
from validation_store import load_snapshot, save_snapshot


def bundle():
    root = Path(__file__).resolve().parents[1]
    sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip()
    common = dict(evidence="POINT_IN_TIME", source="synthetic test evidence", available_at=CUTOFF, retrieved_at=CUTOFF)
    members = ["UP","DOWN","FLAT"]
    cal = xcals.get_calendar("XNYS")
    bars = []
    for ticker, frame in frames().items():
        for r in frame.to_dict("records"):
            date = r.pop("Date").strftime("%Y-%m-%d")
            close = cal.session_close(date).isoformat()
            bars.append(dict(common, security_id=ticker, session=date, timestamp=date,
                             timestamp_kind="session_label", available_at=close, adjustment_available_at=close,
                             provider="fixture",feed="fixture",adjustment_basis="unadjusted",
                             adjustment_vintage="POINT_IN_TIME",adjustment_source="fixture ledger", **r))
    return {
        "context":dict(signal_session=DAY, decision_cutoff_utc=CUTOFF, source_commit=sha,
                       universe_id="fixture", history_start="2025-11-01", configuration={"fixture":1}),
        "rosters":[dict(common, universe_id="fixture", session=DAY, complete=True, security_ids=members)],
        "members":[dict(common, universe_id="fixture", effective_from="2020-01-01", security_id=t,
                        ticker=t, company=t, sector="fixture", status="listed") for t in members],
        "events":[dict(common, security_id=t, certainty="CONFIRMED", metadata={"next_earnings_date":"2026-12-20"})
                  for t in members], "bars":bars,
    }


class ArchiveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = bundle()
        cls.base = replay(cls.data)

    def test_snapshot_immutability(self):
        data = copy.deepcopy(self.data)
        later = "2026-11-30T22:00:00Z"
        bar = data["bars"][-1]
        data["bars"] += [dict(bar, session="2026-11-30", timestamp="2026-11-30", available_at=later),
                         dict(bar, Close=999, available_at=later)]
        data["members"].append(dict(data["members"][0], status="delisted", available_at=later))
        data["events"].append(dict(data["events"][0], certainty="CONFLICT", available_at=later))
        data["rosters"].append(dict(data["rosters"][0],complete=False,available_at=later))
        self.assertEqual(replay(data), self.base)

    def test_snapshot_parity_and_identity(self):
        expected = {r["Ticker"]:r for r in json.loads(GOLDEN.read_text())["signals"]}
        for row in self.base["output"]["signals"]:
            scanner = row["scanner"]
            for key in ("Rank","Quality Score","Candidate Quality","Entry Quality","Action","Setup","Setup Type"):
                self.assertEqual(scanner[key],expected[row["ticker"]][key])
        self.assertTrue(self.base["manifest"]["point_in_time_eligible"])
        data = copy.deepcopy(self.data)
        data["context"]["configuration"]["fixture"] = 2
        self.assertNotEqual(_calculate(data)["id"],self.base["id"])

    def test_reconstructed_prices_and_missing_evidence(self):
        data = copy.deepcopy(self.data)
        data["bars"][0]["adjustment_vintage"] = "RETROSPECTIVE"
        data["events"] = []
        result = _calculate(data)["manifest"]
        self.assertFalse(result["point_in_time_eligible"])
        self.assertEqual(result["evidence"]["bars"], "RECONSTRUCTED")
        self.assertEqual(result["evidence"]["events"], "UNKNOWN")

    def test_universe_denominator(self):
        data = copy.deepcopy(self.data)
        data["members"][0]["status"] = "suspended"
        data["members"][1]["status"] = "delisted"
        data["members"][2]["status"] = "unavailable"
        data["rosters"][0]["security_ids"].append("MISSING")
        result = _calculate(data)["manifest"]["coverage"]
        self.assertEqual((result["requested"],result["ranked"]), (4,0))
        self.assertEqual(set(result["reasons"].values()), {"suspended","delisted","unavailable","missing_membership"})
        self.assertFalse(result["ranking_complete"])

    def test_early_close_and_conflicting_inputs(self):
        data = copy.deepcopy(self.data)
        data["context"]["decision_cutoff_utc"] = "2026-11-27T19:59:59Z"
        with self.assertRaisesRegex(ValueError, "published XNYS"):
            _calculate(data)
        data["context"]["decision_cutoff_utc"] = CUTOFF
        data["bars"].append(dict(data["bars"][0], Volume=0))
        with self.assertRaisesRegex(ValueError, "Conflicting evidence"):
            _calculate(data)

    def test_dedup_restore_revision_and_tamper(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/"validation.sqlite"
            identity = save_snapshot(path,self.base)
            self.assertEqual(save_snapshot(path,self.base),identity)
            saved = load_snapshot(path,identity)
            self.assertEqual(replay(saved["inputs"]), saved)
            data = copy.deepcopy(self.data)
            data["bars"][-1]["Volume"] *= 2
            revision = _calculate(data)
            self.assertNotEqual(save_snapshot(path, revision, identity), identity)
            self.assertEqual(load_snapshot(path,identity), self.base)
            with self.assertRaises(sqlite3.IntegrityError):
                changed = copy.deepcopy(data)
                changed["context"]["configuration"]["fixture"] = 0
                save_snapshot(path, _calculate(changed), "nonexistent")
            with sqlite3.connect(path) as conn:
                self.assertEqual(conn.execute("SELECT count(*) FROM snapshots").fetchone()[0],2)
                conn.execute("UPDATE snapshots SET output='{}' WHERE id=?", (identity,))
            with self.assertRaisesRegex(ValueError,"checksum"):
                load_snapshot(path,identity)

    def test_worker_rejects_caught_network_attempt(self):
        code = """import validation_data as v, socket
def bad(bundle):
    try: socket.getaddrinfo('invalid.example',443)
    except RuntimeError: pass
    return {}
v._calculate = bad
v.worker({})
"""
        p = subprocess.run([sys.executable,"-c",code],cwd=GOLDEN.parents[3],capture_output=True,text=True)
        self.assertNotEqual(p.returncode,0)
        self.assertIn("attempted external access",p.stderr)

    def test_partial_rank_and_bar_integrity(self):
        data = copy.deepcopy(self.data)
        newest = next(r for r in data["bars"] if r["security_id"] == "UP" and r["session"] == DAY)
        newest["High"] = 0
        manifest = _calculate(data)["manifest"]
        self.assertFalse(manifest["coverage"]["ranking_complete"])
        self.assertEqual(manifest["coverage"]["reasons"]["UP"], "invalid_ohlcv")
        newest["timestamp"] = "2026-11-28"
        with self.assertRaisesRegex(ValueError,"session label"):
            _calculate(data)

    def test_future_adjustment_and_earnings_revision(self):
        data = copy.deepcopy(self.data)
        data["bars"][0]["adjustment_available_at"] = "2026-12-01T22:00:00Z"
        self.assertEqual(_calculate(data)["manifest"]["evidence"]["bars"], "RECONSTRUCTED")
        data["events"][0]["metadata"]["next_earnings_date"] = "2026-11-30"
        up = next(r for r in _calculate(data)["output"]["signals"] if r["ticker"] == "UP")
        self.assertEqual(up["event_assessment"]["state"],"HIGH")
        self.assertTrue(up["event_assessment"]["block"])

    def test_missing_vix_and_empty_roster_are_serializable(self):
        data = copy.deepcopy(self.data)
        data["bars"] = [r for r in data["bars"] if r["security_id"] != "^VIX"]
        result = _calculate(data)
        self.assertIsNone(result["output"]["market_regime"]["vix"])
        self.assertIn("^VIX", result["manifest"]["coverage"]["missing_proxies"])
        self.assertFalse(result["manifest"]["coverage"]["ranking_complete"])
        data["members"] = []
        data["rosters"] = []
        self.assertFalse(_calculate(data)["manifest"]["point_in_time_eligible"])

    def test_holiday_and_alias_history(self):
        data = copy.deepcopy(self.data)
        data["context"]["signal_session"] = "2026-11-26"
        with self.assertRaisesRegex(ValueError, "Invalid replay session"):
            _calculate(data)
        data["context"]["signal_session"] = DAY
        old = data["members"][0]
        old["effective_to"] = DAY
        data["members"].append(dict(old, ticker="RENAMED", effective_from=DAY, effective_to=None))
        result = _calculate(data)
        self.assertEqual(next(r["ticker"] for r in result["output"]["signals"] if r["security_id"]=="UP"), "RENAMED")

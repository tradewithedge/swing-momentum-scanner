"""Deterministic regressions for the scanner's lifecycle and persistence."""
import ast
import base64
import copy
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pandas as pd


APP = Path(__file__).resolve().parents[1] / "app.py"
DAY = "2026-11-27"
PREVIOUS = "2026-11-25"
HEALTHY = {"status": "HEALTHY"}
UNIVERSE = "S&P 500"


def scanner_functions():
    # Load production functions and configuration without running Streamlit's page.
    source = ast.parse(APP.read_text(encoding="utf-8"))
    nodes = []
    for node in source.body:
        if isinstance(node, ast.FunctionDef) and node.name == "render_responsive_metrics":
            break
        if isinstance(node, ast.Expr):
            continue
        if isinstance(node, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id == "regime" for target in node.targets
        ):
            continue
        nodes.append(node)
    namespace = {}
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(APP), "exec"), namespace)
    return namespace


def row(ticker="AAA", session=DAY, **changes):
    return {
        "Ticker": ticker, "Setup": "A Long", "Candidate Quality Gate Pass": True,
        "Price Entry Gate Pass": True, "Price Data Block": False, "Latest Date": session,
        "High20": 100.0, "Low20": 90.0, "Close": 99.0, "Volume Ratio": 1.5,
        "Quality Score": 87.0, "Rank": 1, "Candidate Quality": "A",
        "Entry Status": "PRICE READY", "Action": "VERIFY EVENT + STOP",
    } | changes


class LifecycleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = scanner_functions()
        cls.xnys_session_health = staticmethod(cls.app["signal_session_health"])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.state = SimpleNamespace(candidate_lifecycle_cache={})
        self.app.update(
            st=SimpleNamespace(session_state=self.state),
            STATE_DB_DIR=Path(self.temp.name),
            STATE_DB_PATH=Path(self.temp.name) / "scanner.sqlite3",
            durable_store_config=lambda: {"configured": False},
            signal_session_health=lambda session, **kwargs: ("CURRENT", ""),
        )

    def scan(self, *rows, session=DAY, health=HEALTHY):
        return self.app["attach_candidate_lifecycle"](pd.DataFrame(rows), UNIVERSE, session, health)

    def records(self):
        return self.app["load_local_candidate_lifecycle"](UNIVERSE)["records"]

    def test_all_held_does_not_consume_day(self):
        self.scan(row(**{"Price Data Block": True}))
        self.assertIsNone(self.app["load_local_candidate_lifecycle"](UNIVERSE))
        self.assertEqual(self.scan(row())[1]["transitions"], 1)

    def test_partial_hold_can_retry_after_restart(self):
        self.scan(row(), row("BBB", **{"Price Data Block": True}))
        first = self.records()["AAA"]
        self.state.candidate_lifecycle_cache.clear()
        _, meta = self.scan(row(), row("BBB"))
        self.assertEqual(meta["transitions"], 1)
        self.assertEqual(self.records()["AAA"], first)
        self.assertEqual(self.records()["BBB"]["state"], "READY")
        self.assertEqual(self.scan(row(), row("BBB"))[1]["transitions"], 0)

    def test_conflicting_duplicates_cannot_trigger_in_same_scan(self):
        view, meta = self.scan(row(), row(Close=101.0))
        self.assertEqual(meta["transitions"], 0)
        self.assertEqual(view["Lifecycle State"].tolist(), ["UNTRACKED", "UNTRACKED"])

    def test_long_and_short_trigger_boundaries(self):
        evaluate = self.app["_scanner_trigger_evaluation"]
        for direction, reference, wrong, beyond in (
            ("LONG", 100, 99.99, 100.01), ("SHORT", 90, 90.01, 89.99),
        ):
            prior = {
                "direction": direction, "trigger_reference_level": reference,
                "trigger_reference_session": PREVIOUS, "trigger_reference_direction": direction,
            }
            for close in (wrong, reference, beyond):
                for volume in (1.49999, 1.5, 1.50001):
                    with self.subTest(direction=direction, close=close, volume=volume):
                        result = evaluate(row(Close=close, **{"Volume Ratio": volume}), prior, direction, pd.Timestamp(DAY))
                        self.assertEqual(result[0], close == beyond and volume >= 1.5)
            for bad in (
                {"trigger_reference_session": DAY}, {"trigger_reference_session": "2026-11-30"},
                {"trigger_reference_session": ""}, {"trigger_reference_session": "25/11/2026"},
                {"trigger_reference_session": "2026-11-26"}, {"trigger_reference_session": "1900-01-01"},
                {"trigger_reference_direction": "NONE"}, {"trigger_reference_level": 0},
                {"trigger_reference_level": float("nan")},
            ):
                with self.subTest(direction=direction, bad=bad):
                    self.assertFalse(evaluate(row(Close=beyond), prior | bad, direction, pd.Timestamp(DAY))[0])
            for close, volume in ((None, 1.5), (0, 1.5), (beyond, None), (beyond, float("inf"))):
                self.assertFalse(evaluate(
                    row(Close=close, **{"Volume Ratio": volume}), prior, direction, pd.Timestamp(DAY),
                )[0])

    def test_identical_duplicates_and_later_short_trigger(self):
        first = row(session=PREVIOUS, Setup="A Short", Close=89.0)
        view, meta = self.scan(first, first, session=PREVIOUS)
        self.assertEqual(meta["transitions"], 1)
        self.assertEqual(view["Lifecycle State"].tolist(), ["READY", "READY"])
        view, meta = self.scan(row(Setup="A Short", Close=89.0, Low20=87.0))
        self.assertEqual(meta["transitions"], 1)
        self.assertEqual(view.at[0, "Lifecycle State"], "TRIGGER")
        self.assertEqual(view.at[0, "Action"], "VERIFY EVENT + STOP")
        self.assertEqual(view.at[0, "Lifecycle Trigger Level"], 90.0)
        self.assertEqual(view.at[0, "Lifecycle Trigger Ref Session"], PREVIOUS)
        self.assertEqual(self.records()["AAA"]["history"][-1]["trigger_close"], 89.0)

    def test_price_and_provider_holds_leave_checkpoint_and_history_unchanged(self):
        self.scan(row(session=PREVIOUS), session=PREVIOUS)
        before = self.app["load_local_candidate_lifecycle"](UNIVERSE)
        for status in ("DEGRADED", "RECOVERED", "PROVIDER_FAILURE", "UNKNOWN"):
            with self.subTest(status=status):
                view, meta = self.scan(row(Setup="Neutral"), health={"status": status})
                self.assertEqual(meta["status"], "HOLD")
                self.assertEqual(view.at[0, "Lifecycle State"], "READY")
                self.assertIn("DATA HOLD", view.at[0, "Lifecycle Note"])
        for changes in (
            {"Price Data Block": True}, {"Price Data Block": None},
            {"Latest Date": PREVIOUS}, {"Latest Date": None},
            {"Price Entry Gate Pass": None}, {"Candidate Quality Gate Pass": "True"},
        ):
            view, meta = self.scan(row(**changes))
            self.assertEqual(meta["status"], "HOLD")
            self.assertEqual(view.at[0, "Lifecycle State"], "READY")
        self.assertEqual(self.app["load_local_candidate_lifecycle"](UNIVERSE), before)
        view, _ = self.scan(row(Close=101.0, **{"Price Data Confidence": "MEDIUM"}))
        self.assertEqual(view.at[0, "Lifecycle State"], "TRIGGER")

    def test_xnys_calendar_publication_buffer_and_ambiguous_sessions(self):
        expected = self.app["expected_latest_completed_us_session"]
        session_health = self.xnys_session_health
        for now, completed in (
            ("2026-11-25 17:59", "2026-11-24"),
            ("2026-11-25 18:00", PREVIOUS),
            ("2026-11-26 18:00", PREVIOUS),
            ("2026-11-27 14:59", PREVIOUS),
            ("2026-11-27 15:00", DAY),
            ("2026-11-28 18:00", DAY),
        ):
            with self.subTest(now=now):
                self.assertEqual(expected(now, require_xnys=True), pd.Timestamp(completed))
                with patch.dict(self.app, {
                    "expected_latest_completed_us_session": lambda **args: expected(now, **args),
                    "signal_session_health": session_health,
                }):
                    self.assertEqual(session_health(completed, require_xnys=True)[0], "CURRENT")
        with patch.dict(self.app, {
            "expected_latest_completed_us_session": lambda **args: expected("2026-11-27 14:59", **args),
            "signal_session_health": session_health,
        }):
            for session in (DAY, "2026-11-26", "2026-11-24", "11/25/2026", None, "2026-11-25T13:00:00"):
                self.assertEqual(self.scan(row(session=session), session=session)[1]["status"], "HOLD")
        with patch.dict(self.app, {"get_nyse_calendar": lambda: None, "signal_session_health": session_health}):
            self.assertTrue(pd.isna(expected("2026-11-25 18:00", require_xnys=True)))
            self.assertEqual(self.scan(row())[1]["status"], "HOLD")
        self.assertIsNone(self.app["load_local_candidate_lifecycle"](UNIVERSE))

    def test_older_sessions_and_render_only_replays_do_not_write(self):
        self.scan(row())
        with patch.dict(self.app, {"persist_candidate_lifecycle": Mock(side_effect=AssertionError("unexpected write"))}):
            for session in (DAY, PREVIOUS):
                self.assertEqual(self.scan(row(session=session), session=session)[1]["transitions"], 0)

    def test_transition_matrix_rediscovery_and_history_cap(self):
        date_range = self.app["get_nyse_calendar"]().sessions_in_range("2026-08-01", DAY)
        dates = [d.strftime("%Y-%m-%d") for d in date_range]
        for index, changes in enumerate((
            {"Setup": "Long Watch", "Candidate Quality Gate Pass": False},
            {"Price Entry Gate Pass": False},
            {},
            {"Close": 101.0},
            {"Setup": "Neutral"},
            {"Setup": "A Short"},
        )):
            view, _ = self.scan(row(session=dates[index], **changes), session=dates[index])
            self.assertEqual(
                view.at[0, "Lifecycle State"],
                ("WATCH", "DEVELOPING", "READY", "TRIGGER", "INVALIDATED", "READY")[index],
            )
        record = self.records()["AAA"]
        self.assertEqual(record["first_seen_session"], dates[0])
        self.assertEqual(record["cycle_started_session"], dates[5])
        self.assertEqual(record["trigger_confirmed_session"], "")
        self.assertIsNone(record["trigger_confirmed_close"])
        self.assertIsNone(record["trigger_confirmed_volume_ratio"])
        self.assertEqual(record["history"][0]["event"], "DISCOVERED")
        self.assertEqual(record["history"][3]["trigger_volume_ratio"], 1.5)
        self.assertEqual(record["history"][5]["event"], "REDISCOVERED")

        for index, day in enumerate(dates[6:]):
            setup = "Neutral" if index % 2 == 0 else "A Short"
            self.scan(row(session=day, Setup=setup), session=day)
        final = self.records()["AAA"]
        self.assertEqual([event["session"] for event in final["history"]], dates[-40:])
        self.assertEqual(final["history"][-1]["to"], final["state"])
        for previous, current in zip(final["history"], final["history"][1:]):
            self.assertEqual(previous["to"], current["from"])
        local = self.app["load_local_candidate_lifecycle"](UNIVERSE)
        with self.github(local):
            self.assertEqual(self.app["load_durable_candidate_lifecycle"](UNIVERSE)[0], local)

    def test_legacy_schema_v1_restore_and_unverified_active(self):
        # Pre-trigger P2F.1 record shape: no trigger-reference or confirmation fields.
        legacy = self.app["_empty_lifecycle_store"](UNIVERSE) | {
            "last_processed_session": PREVIOUS + "T00:00:00",
            "records": {
                "AAA": {"ticker": "AAA", "state": "READY", "direction": "LONG",
                        "first_seen_session": PREVIOUS, "last_seen_session": PREVIOUS,
                        "history": [{"session": PREVIOUS, "event": "DISCOVERED", "from": "NEW", "to": "READY"}]},
                "BBB": {"ticker": "BBB", "state": "ACTIVE", "direction": "LONG",
                        "last_seen_session": PREVIOUS, "history": []},
            },
        }
        self.app["save_local_candidate_lifecycle"](UNIVERSE, legacy, None)
        self.assertEqual(self.app["load_local_candidate_lifecycle"](UNIVERSE), legacy)
        with self.github(legacy):
            self.assertEqual(self.app["load_durable_candidate_lifecycle"](UNIVERSE)[0], legacy)
        view, _ = self.scan(row(Close=101.0), row("BBB", Setup="Neutral"))
        self.assertEqual(view["Lifecycle State"].tolist(), ["READY", "UNTRACKED"])
        self.assertIn("unverified", view.at[1, "Lifecycle Note"])
        self.assertEqual(self.records()["BBB"], legacy["records"]["BBB"])
        self.assertEqual(self.records()["AAA"]["trigger_reference_session"], DAY)

    def github(self, remote, **overrides):
        config = {
            "configured": True, "repository": "owner/repo", "branch": "scanner-state",
            "token": "fake", "path_prefix": "scanner_snapshots",
        }
        return patch.dict(self.app, {
            "durable_store_config": lambda: config,
            "_durable_universe_allowed": lambda name: (True, ""),
            "_github_ensure_state_branch": lambda cfg: (True, ""),
            "http_get": Mock(return_value=self.github_response(remote)),
            "http_request": Mock(return_value=SimpleNamespace(status_code=201)),
        } | overrides)

    @staticmethod
    def github_response(store, sha="fixture-sha"):
        if store is None:
            return SimpleNamespace(status_code=404)
        content = base64.b64encode(json.dumps(store).encode()).decode()
        return SimpleNamespace(status_code=200, json=lambda: {"content": content, "sha": sha})

    def test_restore_precedence_cache_and_divergent_equal_date(self):
        self.scan(row(session=PREVIOUS), session=PREVIOUS)
        local = self.app["load_local_candidate_lifecycle"](UNIVERSE)
        current = self.app["_empty_lifecycle_store"](UNIVERSE) | {"last_processed_session": DAY}
        with self.github(current):
            store, _, conflict, source = self.app["load_best_candidate_lifecycle"](UNIVERSE)
            self.assertFalse(conflict)
            self.assertIn("GitHub", source)
            self.assertEqual(store["last_processed_session"], DAY + "T00:00:00")
        self.state.candidate_lifecycle_cache.clear()
        with self.github(self.app["_empty_lifecycle_store"](UNIVERSE)):
            store, _, conflict, source = self.app["load_best_candidate_lifecycle"](UNIVERSE)
            self.assertFalse(conflict)
            self.assertIn("SQLite", source)
            self.assertEqual(store, local)
        remote = copy.deepcopy(local)
        remote["records"]["AAA"]["rank"] = 9
        with self.github(remote):
            store, _, conflict, source = self.app["load_best_candidate_lifecycle"](UNIVERSE)
            self.assertTrue(conflict)
            self.assertIn("same-session copies disagree", source)
            self.assertEqual(store, local)
            self.assertEqual(self.scan(row())[1]["transitions"], 0)
            self.app["http_request"].assert_not_called()

    def test_corrupt_local_history_restores_durable_copy_without_overwriting(self):
        self.scan(row(session=PREVIOUS), session=PREVIOUS)
        good = self.app["load_local_candidate_lifecycle"](UNIVERSE)
        broken = copy.deepcopy(good)
        broken["records"]["AAA"]["history"] *= 2
        with self.app["_state_db_connect"]() as conn:
            conn.execute("UPDATE candidate_lifecycle SET data_json = ?", (json.dumps(broken),))
        self.state.candidate_lifecycle_cache.clear()
        with self.github(good):
            store, baselines, conflict, message = self.app["load_best_candidate_lifecycle"](UNIVERSE)
            self.assertEqual(store, good)
            self.assertFalse(conflict)
            self.assertNotIn("SQLite", baselines)
            self.assertIn("read failed", message)
            self.assertEqual(self.scan(row(Close=101.0))[1]["transitions"], 1)
        with self.assertRaises(ValueError):
            self.app["load_local_candidate_lifecycle"](UNIVERSE)

    def test_unavailable_or_corrupt_remote_does_not_write_remote(self):
        self.scan(row(session=PREVIOUS), session=PREVIOUS)
        for bad_read in (
            Mock(side_effect=TimeoutError("timeout")),
            Mock(return_value=SimpleNamespace(status_code=403)),
            Mock(return_value=SimpleNamespace(status_code=200, json=lambda: {"sha": "blob", "content": "!bad!"})),
        ):
            self.state.candidate_lifecycle_cache.clear()
            with self.github(None, http_get=bad_read):
                meta = self.scan(row())[1]
                self.assertIn("GitHub lifecycle read failed", meta["message"])
                self.app["http_request"].assert_not_called()
        self.assertEqual(len(self.records()), 1)

    def test_first_durable_write_and_partial_failure(self):
        with self.github(None):
            self.assertEqual(self.scan(row(session=PREVIOUS), session=PREVIOUS)[1]["status"], "UPDATED")
            data = self.app["http_request"].call_args.kwargs["json"]
            self.assertNotIn("sha", data)
            self.assertEqual(data["branch"], "scanner-state")
        before = self.app["load_local_candidate_lifecycle"](UNIVERSE)
        with self.github(before, http_request=Mock(return_value=SimpleNamespace(status_code=503))):
            meta = self.scan(row(Close=101.0))[1]
            self.assertEqual(meta["status"], "UPDATED")
            self.assertIn("GitHub lifecycle save failed", meta["message"])
            self.assertEqual(self.records()["AAA"]["state"], "TRIGGER")

    def test_both_writes_fail_and_retry_without_advancing_cache(self):
        self.scan(row(session=PREVIOUS), session=PREVIOUS)
        initial = self.app["load_local_candidate_lifecycle"](UNIVERSE)
        with self.github(initial, http_request=Mock(side_effect=TimeoutError("write timeout"))):
            with patch.dict(self.app, {"save_local_candidate_lifecycle": Mock(side_effect=OSError("disk full"))}):
                view, meta = self.scan(row(Close=101.0))
                self.assertEqual(meta["status"], "SAVE FAILED")
                self.assertEqual(meta["transitions"], 0)
                self.assertEqual(view.at[0, "Lifecycle State"], "READY")
                self.assertEqual(self.state.candidate_lifecycle_cache[UNIVERSE], initial)
        self.assertEqual(self.app["load_local_candidate_lifecycle"](UNIVERSE), initial)
        self.assertEqual(self.scan(row(Close=101.0))[1]["transitions"], 1)

    def test_sqlite_compare_and_swap_rejects_stale_writer(self):
        self.scan(row(session=PREVIOUS), session=PREVIOUS)
        initial = self.app["load_local_candidate_lifecycle"](UNIVERSE)
        self.scan(row(Close=101.0))
        newer = self.app["load_local_candidate_lifecycle"](UNIVERSE)
        with self.assertRaises(self.app["LifecycleConflict"]):
            self.app["save_local_candidate_lifecycle"](UNIVERSE, initial, initial)
        self.assertEqual(self.app["load_local_candidate_lifecycle"](UNIVERSE), newer)

    def test_conflict_reloads_and_never_overwrites_newer_remote(self):
        self.scan(row(session=PREVIOUS), session=PREVIOUS)
        prior = self.app["load_local_candidate_lifecycle"](UNIVERSE)
        newer = prior | {"last_processed_session": "2026-11-30T00:00:00"}
        getter = Mock(side_effect=[
            self.github_response(prior), self.github_response(prior),
            self.github_response(newer, "new"), self.github_response(newer, "new"),
        ])
        put = Mock(return_value=SimpleNamespace(status_code=409))
        with self.github(prior, http_get=getter, http_request=put):
            meta = self.scan(row(Close=101.0))[1]
            self.assertEqual(meta["transitions"], 0)
            self.assertIn("Older session ignored", meta["message"])
            self.assertEqual(put.call_count, 1)
            self.assertEqual(self.app["load_local_candidate_lifecycle"](UNIVERSE), prior)

    def test_conflict_reapplies_pending_rows_to_winning_store(self):
        self.scan(row(session=PREVIOUS), session=PREVIOUS)
        prior = self.app["load_local_candidate_lifecycle"](UNIVERSE)
        advance = self.app["_advance_candidate_lifecycle"]
        winner, _, _ = advance({"AAA": row(Close=101.0)}, prior, pd.Timestamp(DAY))
        getter = Mock(side_effect=[
            self.github_response(prior), self.github_response(prior),
            self.github_response(winner, "winner"), self.github_response(winner, "winner"),
            self.github_response(winner, "winner"),
        ])
        put = Mock(side_effect=[SimpleNamespace(status_code=409), SimpleNamespace(status_code=200)])
        with self.github(prior, http_get=getter, http_request=put):
            meta = self.scan(row(Close=101.0), row("BBB"))[1]
            self.assertEqual(meta["transitions"], 1)
            self.assertEqual(put.call_args.kwargs["json"]["sha"], "winner")
            self.assertEqual(self.records()["AAA"], winner["records"]["AAA"])
            self.assertEqual(self.records()["BBB"]["state"], "READY")

    def test_equivalent_durable_copy_does_not_write(self):
        self.scan(row())
        local = self.app["load_local_candidate_lifecycle"](UNIVERSE)
        with self.github(local | {"updated_at": "other timestamp"}):
            self.assertIn("already matches", self.app["save_durable_candidate_lifecycle"](UNIVERSE, local, local))
            self.app["http_request"].assert_not_called()

    def test_streamlit_scanner_entry_smoke(self):
        from datetime import datetime
        from streamlit.testing.v1 import AppTest
        import requests
        import yfinance

        current = self.app["expected_latest_completed_us_session"](require_xnys=True)
        session = current.strftime("%Y-%m-%d")
        prior_session = self.app["get_nyse_calendar"]().previous_session(current).strftime("%Y-%m-%d")
        self.scan(row(session=prior_session), session=prior_session)
        # Seed the same session-state inputs the scanner receives after ranking.
        # The real Streamlit file executes attach, filters and rendering.
        ranked = pd.DataFrame([row(session=session, Close=101.0, **{
            "Main Reason": "Price ready", "Tradeable": True, "Regime Aligned": True,
            "Adjusted Score": 87, "Momentum Score": 65, "RSI14": 55,
        })])
        app = AppTest.from_file(str(APP), default_timeout=30)
        app.session_state["scan_df"] = ranked.copy()
        app.session_state["scan_ranked_df"] = ranked.copy()
        app.session_state["scan_ranked_regime_label"] = "NEUTRAL"
        app.session_state["scan_ranked_engine_version"] = self.app["ENGINE_VERSION"]
        app.session_state["scan_data_engine_version"] = self.app["ENGINE_VERSION"]
        app.session_state["scan_signal_session"] = current
        app.session_state["scan_universe_name"] = UNIVERSE
        app.session_state["scan_timestamp"] = datetime.now()
        app.session_state["provider_health"] = HEALTHY
        # Copy the fixture into the database path used by the actual app.
        db_target = Path(self.temp.name) / "phase2b_scanner_state.sqlite3"
        with self.app["_state_db_connect"]() as source, self.app["sqlite3"].connect(db_target) as dest:
            source.backup(dest)

        response = requests.Response()
        response.status_code = 404
        response._content = b""
        empty_history = Mock()
        empty_history.history.return_value = pd.DataFrame()
        with (
            patch.dict("os.environ", {"SWING_SCANNER_STATE_DIR": self.temp.name}),
            patch.object(requests.Session, "request", return_value=response),
            patch.object(yfinance, "download", return_value=pd.DataFrame()),
            patch.object(yfinance, "Ticker", return_value=empty_history),
        ):
            app.run()
            self.assertFalse(app.exception, [e.message for e in app.exception])
            result = app.session_state["scan_ranked_df"]
            self.assertEqual(result.at[0, "Lifecycle State"], "TRIGGER")
            self.assertEqual(result.at[0, "Lifecycle Trigger Ref Session"], prior_session)
            self.assertEqual(result.at[0, "Lifecycle Trigger Confirmed"], session)
            for column in ("Candidate Quality", "Entry Status", "Action", "Rank", "Adjusted Score"):
                self.assertEqual(result.at[0, column], ranked.at[0, column])
            self.assertTrue(any("TRIGGER 1" in item.value for item in app.caption))
            self.assertTrue(any(
                "Lifecycle State" in frame.value.columns and "TRIGGER" in frame.value["Lifecycle State"].tolist()
                for frame in app.dataframe
            ))
            app.run()
            self.assertFalse(app.exception, [e.message for e in app.exception])
            self.assertEqual(app.session_state["scan_ranked_df"].at[0, "Lifecycle State"], "TRIGGER")
        with self.app["sqlite3"].connect(db_target) as conn:
            payload = json.loads(conn.execute("SELECT data_json FROM candidate_lifecycle").fetchone()[0])
        self.assertEqual(len(payload["records"]["AAA"]["history"]), 2)

    def test_conflict_with_unavailable_winner_holds_both_stores(self):
        self.scan(row(session=PREVIOUS), session=PREVIOUS)
        initial = self.app["load_local_candidate_lifecycle"](UNIVERSE)
        getter = Mock(side_effect=[
            self.github_response(initial), self.github_response(initial),
            TimeoutError("cannot read conflict winner"), TimeoutError("still unavailable"),
        ])
        put = Mock(return_value=SimpleNamespace(status_code=409))
        with self.github(initial, http_get=getter, http_request=put):
            meta = self.scan(row(Close=101.0))[1]
            self.assertEqual(meta["status"], "HOLD")
            self.assertIn("comparison store is unavailable", meta["message"])
        self.assertEqual(put.call_count, 1)
        self.assertEqual(self.app["load_local_candidate_lifecycle"](UNIVERSE), initial)

    def test_restore_compatible_same_session_progress(self):
        self.scan(row())
        local = self.app["load_local_candidate_lifecycle"](UNIVERSE)
        complete, _, _ = self.app["_advance_candidate_lifecycle"](
            {"BBB": row("BBB")}, local, pd.Timestamp(DAY),
        )
        with self.github(complete):
            selected, _, conflict, _ = self.app["load_best_candidate_lifecycle"](UNIVERSE)
        self.assertFalse(conflict)
        self.assertEqual(selected["records"], complete["records"])

    def test_matching_409_is_already_processed_without_duplicate_event(self):
        self.scan(row(session=PREVIOUS), session=PREVIOUS)
        local = self.app["load_local_candidate_lifecycle"](UNIVERSE)
        winner, _, _ = self.app["_advance_candidate_lifecycle"](
            {"AAA": row(Close=101.0)}, local, pd.Timestamp(DAY),
        )
        getter = Mock(side_effect=[
            self.github_response(local), self.github_response(local),
            self.github_response(winner, "winner"), self.github_response(winner, "winner"),
        ])
        put = Mock(return_value=SimpleNamespace(status_code=409))
        with self.github(local, http_get=getter, http_request=put):
            view, meta = self.scan(row(Close=101.0))
            self.assertEqual(meta["status"], "CURRENT")
            self.assertEqual(meta["transitions"], 0)
            self.assertEqual(view.at[0, "Lifecycle State"], "TRIGGER")
            self.assertEqual(len(winner["records"]["AAA"]["history"]), 2)
            self.assertEqual(put.call_count, 1)

    def test_same_direction_rediscovery_must_earn_new_reference(self):
        dates = ("2026-11-18", "2026-11-19", "2026-11-20", "2026-11-23", "2026-11-24", PREVIOUS)
        changes = ({}, {"Close": 101.0}, {"Close": 102.0}, {"Setup": "Neutral"},
                   {"High20": 110.0, "Close": 109.0}, {"High20": 112.0, "Close": 111.0})
        for expected, session, values in zip(
            ("READY", "TRIGGER", "TRIGGER", "INVALIDATED", "READY", "TRIGGER"), dates, changes,
        ):
            view, meta = self.scan(row(session=session, **values), session=session)
            self.assertEqual(view.at[0, "Lifecycle State"], expected)
            self.assertEqual(meta["transitions"], int(session != dates[2]))
        record = self.records()["AAA"]
        self.assertEqual(record["cycle_started_session"], dates[4])
        self.assertEqual(record["trigger_reference_session"], dates[4])
        self.assertEqual(record["trigger_reference_level"], 110.0)
        self.assertEqual(record["history"][1]["trigger_reference_level"], 100.0)
        self.assertEqual(record["history"][3]["event"], "REDISCOVERED")


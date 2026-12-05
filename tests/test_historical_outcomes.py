import copy
import json
import unittest
from pathlib import Path

from historical_outcomes import calendar_window, fixed, measure, number
from validation_data import checksum

FIX = json.loads((Path(__file__).parent/"fixtures/p2g2/paths.json").read_bytes())


def example():
    day = FIX["signal"]
    cal, days = calendar_window(day)
    row = dict(security_id="TEST", scanner={"Setup":"A Long", "Action":"VERIFY EVENT + STOP",
               "Price Data Block":False, "Price Entry Gate Pass":True},
               event_assessment=dict(block=False,certainty="CONFIRMED"))
    output = {"signals":[row]}
    manifest = dict(signal_session=day, decision_cutoff_utc=day+"T23:00:00Z",
                    signal_hash=checksum(output), input_checksums={})
    snapshot = dict(id=checksum(manifest), inputs={}, output=output, manifest=manifest)
    bars = []
    for d in days:
        stamp = cal.session_close(d).isoformat()
        bars.append(dict(session=d, timestamp=stamp, available_at=stamp, basis="as_traded",
                         currency="USD", market_session="regular",
                         **dict(zip(("open","high","low","close"), FIX["regular_raw_ohlc"]))))
    reg = dict(scope="synthetic-engineering", cutoff="2026-12-31T23:00:00Z",
               development=["2026-11-01","2026-12-31"], validation=["2027-01-01","2027-03-31"],
               holdout=["2027-04-01","2027-06-30"])
    data = dict(source="synthetic ledger", feed="synthetic-regular-USD", vintage="v1",security_id="TEST",bars=bars,actions=[],
                aliases=[],terminal=[],gaps=[],available_at=reg["cutoff"],
                action_coverage=dict(verified=True,start=day,end=days[-1],
                                     available_at=day+"T20:00:00Z"))
    data["plan"] = dict(id="p1", snapshot_id=snapshot["id"],security_id="TEST",
                        available_at=day+"T22:59:00Z",direction="LONG",price_clear=True,
                        event_clear=True,stop_clear=True,order="S1_OPEN",basis="S0_RAW",
                        min="99",max="101",stop="92",target="118")
    return snapshot,row,data,reg


class PathTests(unittest.TestCase):
    def setUp(self):
        self.s,self.row,self.data,self.reg = example()
        self.b = self.data["bars"]

    def run_path(self,h=5):
        return measure(self.s,self.row,self.data,self.reg,h)

    def split(self,i,new,old):
        day = self.b[i]["session"]
        self.data["actions"].append(dict(kind="split",id=f"split-{i}",session=day,
            new_shares=new,old_shares=old,effective_at=calendar_window(FIX["signal"])[0].session_open(day).isoformat(),
            available_at=self.b[i]["timestamp"]))

    def test_sessions_reference_and_signed_excursions(self):
        for side in ("long","short"):
            self.row["scanner"]["Setup"] = "A "+side.title()
            for h in (5,10,20):
                meta,path,_ = self.run_path(h)
                self.assertEqual(meta["expected"][:5], FIX["first_five"])
                self.assertEqual(len(meta["expected"]),h)
                self.assertEqual([path[k] for k in ("signed_return","mfe","mae")], FIX[side])
                self.assertEqual(path["raw_return"],FIX["long"][0])
        self.assertIn("18:00",self.b[1]["timestamp"])

    def test_signal_bar_poison_and_mislabel(self):
        before = self.run_path()
        self.b.append(dict(self.b[0],session=FIX["signal"],high="9999"))
        self.assertEqual(before,self.run_path())
        self.b[0]["timestamp"] = FIX["signal"]+"T21:00:00Z"
        with self.assertRaises(ValueError): self.run_path()

    def test_two_for_one_reverse_split_and_signal_immutability(self):
        before = copy.deepcopy(self.s)
        self.split(1,2,1)
        for bar in self.b[1:3]:
            bar.update(open="50",high="56",low="47.5",close="51")
        self.split(3,1,2)
        self.assertEqual(self.run_path()[1]["mfe"],FIX["long"][1])
        self.assertEqual(self.run_path()[1]["mae"],FIX["long"][2])
        self.assertEqual(self.s,before)
        self.data["actions"].pop()
        for bar in self.b[3:]:
            bar.update(open="50",high="56",low="47.5",close="51")
        self.assertEqual(self.run_path()[1]["raw_return"],"0.020000000000")

    def test_s1_split_keeps_reference_and_translates_plan(self):
        self.split(0,2,1)
        for key in ("min","max","target","stop"):
            self.data["plan"][key] = str(2*int(self.data["plan"][key]))
        _,path,trade = self.run_path()
        self.assertEqual(path["raw_return"],FIX["long"][0])
        self.assertEqual(trade["realized_r"],"0.625000000000")

    def test_double_adjustment_or_conflict_fails_closed(self):
        self.b[0]["basis"] = "split_adjusted"
        self.assertEqual(self.run_path()[1]["status"],"CENSORED")
        self.split(1,2,1)
        self.data["actions"] *= 2
        with self.assertRaises(ValueError): self.run_path()

    def test_dividend_terminal_and_unknown_direction(self):
        self.row["scanner"]["Setup"] = "Neutral"
        self.data["actions"] = [dict(id="d",kind="dividend",session=self.b[1]["session"],
                                     available_at=self.b[1]["timestamp"])]
        path = self.run_path()[1]
        self.assertEqual(path["raw_return"],FIX["long"][0])
        self.assertIsNone(path["signed_return"])
        for kind in ("merger","delisting","spinoff","suspension"):
            self.data["actions"][0]["kind"] = kind
            self.assertEqual(self.run_path()[1]["status"],"CENSORED")

    def test_maturity_gap_and_horizon_independence(self):
        self.reg["cutoff"] = self.b[4]["timestamp"]
        self.assertEqual(self.run_path()[1]["status"],"RESOLVED")
        self.assertEqual(self.run_path(10)[1]["status"],"PENDING")
        old = self.b.pop(2)
        meta,path,_ = self.run_path()
        self.assertIn(old["session"],meta["missing"])
        self.assertIsNone(path["raw_return"])
        self.b[0]["open"] = None
        self.assertEqual(self.run_path()[2]["status"],"CENSORED")

    def test_late_cutoff_holdout_and_cross_boundary(self):
        self.s["manifest"]["decision_cutoff_utc"] = self.b[0]["timestamp"]
        self.assertEqual(self.run_path()[1]["status"],"LATE_SIGNAL")
        self.s,self.row,self.data,self.reg = example()
        self.reg["development"][1] = FIX["signal"]
        self.assertEqual(self.run_path()[1]["status"],"OUTSIDE_SPLIT")
        self.reg.update(development=["2024-01-01","2024-12-31"],validation=["2025-01-01","2025-12-31"],
                        holdout=["2026-01-01","2026-12-31"])
        self.assertEqual(self.run_path()[1]["status"],"SEALED_HOLDOUT")

    def test_wait_clearance_late_plan_and_no_fill(self):
        self.data["plan"]["min"]="100.01"
        self.assertEqual(self.run_path()[2]["status"],"NO_FILL")
        self.data["plan"]["available_at"]=self.b[0]["timestamp"]
        self.assertEqual(self.run_path()[2]["status"],"NO_VERIFIED_PLAN")
        self.row["scanner"]["Action"]="WAIT FOR QUALITY"
        self.data["plan"]["available_at"]=FIX["signal"]+"T20:00:00Z"
        self.assertEqual(self.run_path()[2]["status"],"NO_VERIFIED_PLAN")

    def test_stop_target_ambiguity_and_exact_reachable_excursions(self):
        self.b[0].update(low="92", high="118")
        self.assertEqual(self.run_path()[2]["status"],"AMBIGUOUS")
        self.b[0]["high"]="105"
        trade = self.run_path()[2]
        self.assertEqual(trade["mae_r"],"-1.000000000000")
        self.assertIsNone(trade["mfe_r"])
        self.b[0].update(low="100", high="118")
        trade = self.run_path()[2]
        self.assertEqual(trade["realized_r"],"2.250000000000")
        self.assertEqual(trade["mae_r"],"0.000000000000")

    def test_short_gap_and_missing_after_exit(self):
        self.row["scanner"]["Setup"]="Short Watch"
        self.data["plan"].update(direction="SHORT",stop="108",target="83")
        self.b[0].update(high="102",low="95",close="99")
        self.b[1].update(open="110",high="140",low="80")
        self.b.pop(3)
        _,path,trade=self.run_path()
        self.assertEqual(path["status"],"CENSORED")
        self.assertEqual(trade["realized_r"],"-1.250000000000")
        self.assertEqual(trade["mae_r"],trade["realized_r"])
        self.assertEqual(trade["mfe_r"],"0.625000000000")

    def test_round_ties_exact(self):
        self.assertEqual(fixed(number("1.0000000000005")),"1.000000000000")
        self.assertEqual(fixed(number("1.0000000000015")),"1.000000000002")

    def test_dividend_alias_and_terminal_evidence(self):
        day = self.b[1]["session"]
        event = dict(id="change",session=day,available_at=self.b[1]["timestamp"])
        self.data["aliases"] = [dict(event,one_to_one_verified=True)]
        self.assertEqual(self.run_path()[1]["status"],"RESOLVED")
        self.data["terminal"] = [dict(event,consideration="120")]
        self.assertEqual(self.run_path()[1]["status"],"CENSORED")
        self.data["terminal"][0]["available_at"]="2027-01-05T20:00:00Z"
        self.assertEqual(self.run_path()[1]["status"],"RESOLVED")
        self.data["action_coverage"]["verified"]=False
        self.assertEqual(self.run_path()[1]["status"],"CENSORED")

    def test_intraday_split_duplicate_economic_event_and_unusable_plan(self):
        self.split(1,2,1)
        self.data["actions"][0]["effective_at"] = self.b[1]["timestamp"]
        self.assertEqual(self.run_path()[1]["status"],"CENSORED")
        self.data["actions"].append(dict(self.data["actions"][0],id="another"))
        with self.assertRaisesRegex(ValueError,"Ambiguous split"): self.run_path()
        self.data["actions"]=[]
        self.data["plan"]["additional_constraints"]=["intra-day confirmation"]
        self.assertEqual(self.run_path()[2]["status"],"UNSUPPORTED_PLAN")

    def test_future_split_cannot_change_frozen_outputs(self):
        before = self.run_path()
        original = copy.deepcopy(self.s)
        self.split(1,2,1)
        self.data["actions"][0]["available_at"]="2027-01-01T18:00:00Z"
        self.assertEqual(self.run_path(),before)
        self.assertEqual(self.s,original)

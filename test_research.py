"""Offline tests; invented values only."""
import json
import socket
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from datetime import date
from fractions import Fraction as Q
from pathlib import Path
from unittest.mock import patch
import research as r


class PaperResearchTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = Path(self.tmp.name) / "ledger.sqlite"

    def snapshot(self, p=100, o="100.35", close="100.175", prev="100.17"):
        return r.Features(*[None if v is None else Q(v) for v in (p,o,prev,close)])

    def test_threshold_equality_for_gap_up_and_down(self):
        self.assertEqual(r.choose(self.snapshot())["B1"], (-1, "SIGNAL"))
        self.assertEqual(r.choose(self.snapshot(o="99.65",close="99.825"))["B1"], (1, "SIGNAL"))

    def test_rejection_of_small_faded_and_crossed_gap(self):
        for o, close in [("100.3499","100.24"),("100.35","100.1749"),
                         ("99.65","99.8251"),("100.5","99.9")]:
            with self.subTest(o=o, close=close):
                self.assertEqual(r.choose(self.snapshot(o=o,close=close))["B1"], (0,"FLAT"))

    def test_missing_price_is_not_flat_for_policy_that_needs_it(self):
        signal=r.choose(self.snapshot(p=None))
        self.assertEqual(signal["B1"],(0,"NO_FEATURE"))
        self.assertEqual(signal["M240"],(1,"SIGNAL"))
        self.assertEqual(signal["FLAT"],(0,"FLAT"))

    def test_session_boundary_no_backward_substitute(self):
        cases=[("2017-12-29","2018-01-02",100,None),
               ("2017-01-02","2017-01-07",100,None),
               ("2017-01-02","2017-01-05",None,None),
               ("2017-01-02","2017-01-06",100,Q(100))]
        for previous,current,mark,expected in cases:
            self.assertEqual(r.anchor((date.fromisoformat(previous),None if mark is None else Q(mark)),
                                      date.fromisoformat(current)),expected)

    def test_leg_costs_and_symmetric_price_round_trip(self):
        self.assertEqual(r.economics(Q(100),Q(104),1,1,4),
                         dict(gross=4000000,slippage=20400,fees=81600,net=3898000,net_bp_micro=389800000))
        self.assertEqual(r.economics(Q(104),Q(100),-1,1,4)["net"],3898000)
        self.assertLess(r.economics(Q(100),Q(104),1,2,6)["net"],3898000)

    def test_corrupt_missing_and_duplicate_marks(self):
        self.assertEqual(r.exact_price("100.1"),Q(1001,10))
        for v in ("-3","0","NaN","1e2","1,200","100.000000001"):
            self.assertIsNone(r.exact_price(v))
        marks=r.Tape(date(2017,1,2))
        marks.add("10:01","100","101")
        marks.add("10:01","100","101")
        marks.add("10:01","100","101")
        self.assertIsNone(marks.mark("10:01",0))
        self.assertIsNone(marks.mark("10:02",0))

    def test_commit_signal_before_enter_and_enter_before_exit(self):
        tape=list(r.demo())[1]
        order=[]
        mark=tape.mark
        def trace(label,part):
            order.append(label)
            if label=="10:01":
                self.assertEqual(j.events,1)
            if label=="14:01":
                self.assertEqual(j.events,2)
            return mark(label,part)
        tape.mark=trace
        with r.Ledger(self.db,{"fixture":"test"}) as j:
            r.step(tape,Q(100),j,set())
            self.assertEqual(j.events,3)
        self.assertLess(order.index("10:01"),order.index("14:01"))

    def test_no_unresolved_exit_is_dropped_and_halt_is_persistent(self):
        demo=list(r.demo())
        tape=demo[1]
        tape.bars.pop("14:01")
        with r.Ledger(self.db,{"fixture":"test"}) as j:
            res=r.replay(demo,j)["years"]["2017"]
            self.assertEqual(res["B1"]["statuses"]["UNRESOLVED"],1)
            self.assertGreaterEqual(res["B1"]["statuses"]["HALTED"],1)
            self.assertFalse(res["B1"]["screen"]["no_unresolved_or_halt"])
        with r.Ledger(self.db,{"fixture":"test"},verify=True) as j:
            self.assertEqual(res,r.replay(list(demo),j)["years"]["2017"])

    def test_unresolved_reference_blocks_comparison_even_if_B1_is_flat(self):
        tape=list(r.demo())[1]
        tape.bars.pop("14:01")
        with r.Ledger(self.db,{"fixture":"test"}) as j:
            row=r.step(tape,None,j,set())
            cross=r.summarize([row])
            self.assertEqual(row["B1"]["state"],"NO_FEATURE")
            self.assertEqual(row["M240"]["state"],"UNRESOLVED")
            self.assertFalse(cross["B1"]["screen"]["no_unresolved_or_halt"])

    def test_no_entry_is_zero_trades_and_exit_never_requested_for_any_lane(self):
        tape=list(r.demo())[1]
        tape.bars.pop("10:01")
        mark=tape.mark
        def not_exit(label,part):
            self.assertNotEqual(label,"14:01")
            return mark(label,part)
        tape.mark=not_exit
        with r.Ledger(self.db,{"fixture":"test"}) as j:
            row=r.step(tape,Q(100),j,set())
            self.assertEqual(row["B1"],{"state":"NO_ENTRY"})

    def test_future_shock_leaves_initial_commitments_identical(self):
        demo=list(r.demo())[1]
        with r.Ledger(self.db,{"fixture":"test"}) as j:
            r.step(demo,Q(100),j,set())
            before=list(j.rows.values())
        demo.bars["14:01"]=(Q(900),Q(900))
        with r.Ledger(self.db.with_name("future.sqlite"),{"fixture":"test"}) as j:
            r.step(demo,Q(100),j,set())
            after=list(j.rows.values())
        self.assertEqual(before[:2],after[:2])
        self.assertNotEqual(before[-1],after[-1])

    def test_partial_restart_matches_clean_without_duplicate_events(self):
        demo=list(r.demo())[1]
        identity={"fixture":"test"}
        with r.Ledger(self.db,identity) as j:
            r.step(demo,Q(100),j,set(),pause="entry")
        with r.Ledger(self.db,identity) as j:
            r.step(demo,Q(100),j,set())
            j.finish()
            tip=j.tip
        with r.Ledger(self.db.with_name("clean.sqlite"),identity) as clean:
            r.step(demo,Q(100),clean,set())
            self.assertEqual((tip,3),(clean.tip,clean.events))

    def test_modified_body_and_changed_identity_refuse(self):
        demo=list(r.demo())[1]
        with r.Ledger(self.db,{"fixture":"test"}) as j:
            r.step(demo,Q(100),j,set())
        with self.assertRaisesRegex(ValueError,"HOLD_IDENTITY"):
            with r.Ledger(self.db,{},verify=True):
                self.fail("opened wrong study")
        with closing(sqlite3.connect(self.db)) as c, c:
            c.execute("UPDATE events SET body = '{}' WHERE seq = 1")
        with self.assertRaisesRegex(ValueError,"HOLD_CHAIN"):
            with r.Ledger(self.db,{"fixture":"test"},verify=True):
                self.fail("opened changed journal")

    def test_verify_is_readonly_and_refuses_partial_journal(self):
        demo=list(r.demo())[1]
        with r.Ledger(self.db,{"fixture":"test"}) as j:
            r.step(demo,Q(100),j,set(),pause="signal")
        before=self.db.read_bytes()
        with self.assertRaisesRegex(ValueError,"HOLD_INCOMPLETE"):
            with r.Ledger(self.db,{"fixture":"test"},verify=True) as j:
                r.step(demo,Q(100),j,set())
        self.assertEqual(self.db.read_bytes(),before)

    def test_excludes_wrong_year_repeated_or_reverse_dates(self):
        demo=list(r.demo())
        for sample, code in [([r.Tape(date(2019,1,2))],"SCOPE"),(demo[:1]*2,"ORDER"),
                             (list(reversed(demo[:2])),"ORDER")]:
            with r.Ledger(":memory:",{"fixture":"test"}) as j:
                with self.assertRaisesRegex(ValueError,"HOLD_"+code):
                    r.replay(sample,j)

    def test_invalid_archive_no_ledger_or_external_call(self):
        bad=self.db.with_name("bad.zip")
        bad.write_bytes(b"not an archive")
        with patch.object(socket.socket,"connect",side_effect=AssertionError("unwanted network")):
            outcome=r.main(["historical","--archive",str(bad),"--ledger",str(self.db)])
        self.assertEqual(outcome,2)
        self.assertFalse(self.db.exists())

    def test_cli_demo_fresh_resume_and_verify_return_identical_aggregate(self):
        args=[sys.executable,"-B",str(Path(r.__file__).resolve()),"demo","--ledger",str(self.db)]
        first=subprocess.check_output(args)
        second=subprocess.check_output(args)
        third=subprocess.check_output(args+["--verify"])
        self.assertEqual(first,second)
        self.assertEqual(first,third)
        result=json.loads(first)
        self.assertEqual(result["scope"],"SYNTHETIC_DEMO_ONLY")
        self.assertEqual(result["promotion"],"HOLD")
        self.assertEqual(result["real_orders"],0)
        self.assertEqual(set(result["by_policy"]),{"B1","FLAT","M240"})
        self.assertFalse(result["historical_performance_validated"])

    def test_decision_policy_receives_only_four_fields(self):
        self.assertEqual(set(r.Features.__dataclass_fields__),{"previous_close","opening","prior_minute","decision"})
        k=self.snapshot()
        self.assertEqual(k.opening,Q(2007,20))


if __name__=="__main__":
    unittest.main()

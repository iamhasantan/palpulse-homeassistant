"""Regression for the recovered six-hour interval and conservative refusal."""
import unittest
import test_importer  # install HA API test doubles before loading integration
from custom_components.palpulse.native_reconcile import build_native_plan, matches
from custom_components.palpulse.historical_gap import next_native_range
H=3600
CAL=3200
BASE=1798185600
class NativeReconciliationTests(unittest.TestCase):
    def setUp(self):
        self.pulses={}
        for i,n in enumerate([3726,2616,2843,2848,2675,3363]):
            for m in range(60):
                self.pulses[BASE+i*H+m*60]=n//60+int(m<n%60)
        self.rows=[{"start":BASE-H,"state":1646.3921875,"sum":12785.669712509602},
                   {"start":BASE,"state":1647.5565625,"sum":12786.834087509602},
                   {"start":BASE+H,"state":1648.3740625,"sum":12787.651587509601},
                   {"start":BASE+4*H,"state":1650.9240625,"sum":12788.487525009601},
                   {"start":BASE+5*H,"state":1651.885,"sum":12789.448462509601},
                   {"start":BASE+6*H,"state":1652.8184375,"sum":12790.381900009601}]
    def plan(self,rows=None,conflicts=()):
        return build_native_plan(rows if rows is not None else self.rows,self.pulses,CAL,conflicts,BASE+6*H,round(1652.8184375*CAL))
    def test_actual_missing_and_undercount(self):
        plan=self.plan()
        self.assertIsNotNone(plan)
        self.assertAlmostEqual(plan["added_kwh"],1.8684375)
        self.assertEqual([r["start"] for r in plan["changes"]],[BASE+2*H,BASE+3*H,BASE+5*H])
        self.assertAlmostEqual(plan["tail"][-1]["new"][1]-self.rows[-1]["sum"],1.8684375)
        self.assertEqual(plan["tail"][-1]["new"][0],self.rows[-1]["state"])
        corrected={r["start"]:dict(r) for r in self.rows}
        for t in plan["tail"]:
            corrected[t["start"]]={"start":t["start"],"state":t["new"][0],"sum":t["new"][1]}
            self.assertTrue(matches(corrected[t["start"]],t["new"]))
        self.assertIsNone(self.plan(list(corrected.values())))
    def test_partial_or_conflicting_evidence(self):
        del self.pulses[BASE+2*H]
        p=self.plan()
        self.assertTrue(p is None or all(r["start"] not in (BASE+2*H,BASE+3*H) for r in p["changes"]))
        self.assertIsNone(self.plan(conflicts={BASE+H,BASE+4*H}))
    def test_reset_or_wrong_live_cursor(self):
        self.assertIsNone(build_native_plan(self.rows,self.pulses,CAL,(),BASE+6*H,123))
        self.rows[3]["state"]=10
        self.assertIsNone(self.plan())
    def test_recorded_hours_are_audited(self):
        r=[{"start":BASE+i*H} for i in range(7)]
        self.assertIsNone(next_native_range(r,{},(),BASE,BASE+7*H))
        self.assertEqual(next_native_range(r,{},(),BASE,BASE+7*H,audit_recorded=True),(BASE+H,BASE+7*H))

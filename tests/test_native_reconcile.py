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
        for i,n in enumerate([3726,2616,2843,2848,2675,3363,2987]):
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
    def allocation_fixture(self, native=(3200,4800,3200,3200), recorded=(3200,2400,5600,3200)):
        pulses={}
        rows=[{"start":BASE-H,"state":100.0,"sum":200.0}]
        state,total=100.0,200.0
        for i,(a,b) in enumerate(zip(native,recorded)):
            for m in range(60):
                pulses[BASE+i*H+m*60]=a//60+int(m<a%60)
            state+=b/CAL
            total+=b/CAL
            rows.append({"start":BASE+i*H,"state":state,"sum":total})
        return rows,pulses
    def allocation_plan(self,rows,pulses,conflicts=(),diagnostics=None):
        return build_native_plan(rows,pulses,CAL,conflicts,rows[-1]["start"],
                                 round(rows[-1]["state"]*CAL),diagnostics=diagnostics)
    def test_balanced_adjacent_hours_reallocate_not_add(self):
        rows,pulses=self.allocation_fixture()
        diagnostics=[]
        plan=self.allocation_plan(rows,pulses,diagnostics=diagnostics)
        self.assertIsNotNone(plan)
        self.assertEqual(plan["added_kwh"],0)
        self.assertAlmostEqual(plan["redistributed_kwh"],.75)
        self.assertEqual([r["kind"] for r in plan["changes"]],["redistribution","redistribution"])
        self.assertAlmostEqual(plan["changes"][0]["add"],.75)
        self.assertAlmostEqual(plan["changes"][1]["add"],-.75)
        self.assertEqual(plan["tail"][-1]["new"],plan["tail"][-1]["old"])
        self.assertIn("total-preserving",diagnostics[0]["reason"])
        corrected={r["start"]:dict(r) for r in rows}
        for row in plan["tail"]:
            corrected[row["start"]]={"start":row["start"],"state":row["new"][0],"sum":row["new"][1]}
        self.assertIsNone(self.allocation_plan(list(corrected.values()),pulses))
    def test_matched_hour_between_displaced_amounts_is_not_an_addition(self):
        rows,pulses=self.allocation_fixture(native=(3200,4800,3200,3200,3200),
                                             recorded=(3200,2400,3200,5600,3200))
        plan=self.allocation_plan(rows,pulses)
        self.assertIsNotNone(plan)
        self.assertEqual(plan["added_kwh"],0)
        self.assertAlmostEqual(plan["redistributed_kwh"],.75)
        self.assertEqual([r["start"] for r in plan["changes"]],[BASE+H,BASE+3*H])
    def test_unclosed_under_or_overcount_not_added(self):
        rows,pulses=self.allocation_fixture()
        self.assertIsNone(self.allocation_plan(rows,{t:p for t,p in pulses.items() if t<BASE+2*H}))
        self.assertIsNone(self.allocation_plan(rows,{t:p for t,p in pulses.items() if t<BASE+3*H}))
        self.assertIsNone(self.allocation_plan(rows,pulses,conflicts={BASE+2*H}))
    def test_unbalanced_excess_refused_not_partially_added(self):
        rows,pulses=self.allocation_fixture(recorded=(3200,2400,5800,3200))
        self.assertIsNone(self.allocation_plan(rows,pulses))
    def test_raw_total_disagreement_refused(self):
        rows,pulses=self.allocation_fixture()
        rows[-2]["state"]+=.05
        rows[-1]["state"]+=.05
        self.assertIsNone(self.allocation_plan(rows,pulses))
    def test_missing_native_minute_refuses_redistribution(self):
        rows,pulses=self.allocation_fixture()
        del pulses[BASE+2*H+60]
        self.assertIsNone(self.allocation_plan(rows,pulses))
    def test_recorded_hours_are_audited(self):
        r=[{"start":BASE+i*H} for i in range(7)]
        self.assertIsNone(next_native_range(r,{},(),BASE,BASE+7*H))
        self.assertEqual(next_native_range(r,{},(),BASE,BASE+7*H,audit_recorded=True),(BASE+H,BASE+7*H))


from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from custom_components.palpulse import native_reconcile_runtime as runtime

class NativeRuntimeTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        scenario=NativeReconciliationTests()
        scenario.setUp()
        self.plan=scenario.plan()
        self.rows={r["start"]:dict(r) for r in scenario.rows}
        self.saved={"status":"prepared","backup_id":"verified-backup","plan":self.plan}
        self.hass=SimpleNamespace(config=SimpleNamespace(time_zone="Australia/Melbourne"))
        self.importer=test_importer.palpulse.PalPulseImporter(self.hass,test_importer.MAC)
        self.importer._calibration=CAL
        self.importer._last_hour=BASE+6*H
        self.importer._last_total=round(self.rows[BASE+6*H]["state"]*CAL)
        self.importer._accounted_pulses=12345
        self.importer._ack_timestamp=BASE+7*H
        self.importer._gap_count=2
        self.importer._native_repair=self.saved
        self.persisted=[]
        async def save(value):
            self.persisted.append(deepcopy(value))
        self.importer._store.async_save=save
        async def read(*args,**kwargs):
            return [dict(r) for r in self.rows.values()]
        async def write(values):
            for r in values:
                stamp=int(r["start"].timestamp())
                self.rows[stamp]={"start":stamp,"state":r["state"],"sum":r["sum"]}
        self.importer._import=AsyncMock(side_effect=write)
        self.patch_read=patch.object(runtime,"_read_energy",side_effect=read)
        self.patch_read.start()
        self.addCleanup(self.patch_read.stop)
    async def test_resume_after_partially_written_rows(self):
        target=self.plan["tail"][0]
        self.rows[target["start"]]={"start":target["start"],"state":target["new"][0],"sum":target["new"][1]}
        old_total=self.importer._last_total
        old_ack=self.importer._ack_timestamp
        await runtime._verify_and_write(self.importer,self.saved)
        self.assertEqual(self.saved["status"],"complete")
        self.assertEqual(self.importer._gap_count,0)
        self.assertEqual(self.importer._last_total,old_total)
        self.assertEqual(self.importer._ack_timestamp,old_ack)
        self.assertAlmostEqual(self.importer._sum_offset,self.plan["tail"][-1]["new"][1]-12345/CAL)
        writes=self.importer._import.call_args.args[0]
        self.assertNotIn(target["start"],[int(r["start"].timestamp()) for r in writes])
        self.assertEqual(self.persisted[-1]["native_repair"]["status"],"complete")
        self.importer._import.reset_mock()
        await runtime._verify_and_write(self.importer,self.saved)
        self.importer._import.assert_not_called()
        self.assertEqual(self.importer._gap_count,0)
    async def test_signed_repair_uses_existing_journal_and_preserves_live_total(self):
        scenario=NativeReconciliationTests()
        rows,pulses=scenario.allocation_fixture()
        plan=scenario.allocation_plan(rows,pulses)
        self.rows={r["start"]:dict(r) for r in rows}
        self.importer._last_hour=rows[-1]["start"]
        self.importer._last_total=round(rows[-1]["state"]*CAL)
        self.importer._historical_pulses=pulses
        self.saved={"status":"prepared","backup_id":"verified-backup","plan":plan}
        self.importer._native_repair=self.saved
        old=self.importer._last_total
        await runtime._verify_and_write(self.importer,self.saved)
        self.assertEqual(self.saved["status"],"complete")
        self.assertEqual(self.importer._last_total,old)
        self.assertEqual(self.rows[rows[-1]["start"]]["sum"],rows[-1]["sum"])
        self.assertEqual(self.rows[BASE+H]["state"],rows[2]["state"])
        self.assertAlmostEqual(self.rows[BASE+H]["sum"]-self.rows[BASE]["sum"],1.5)
        self.assertAlmostEqual(self.rows[BASE+2*H]["sum"]-self.rows[BASE+H]["sum"],1.0)
        self.assertTrue(self.saved["cost_days"])
        self.importer._import.reset_mock()
        await runtime._verify_and_write(self.importer,self.saved)
        self.importer._import.assert_not_called()
    async def test_unexpected_row_blocks_all_writes(self):
        self.rows[BASE+4*H]["sum"]+=.1
        with self.assertRaisesRegex(ValueError,"Unexpected Recorder energy"):
            await runtime._verify_and_write(self.importer,self.saved)
        self.importer._import.assert_not_called()
    async def test_conflicting_native_after_preparation_blocks_all_writes(self):
        self.importer._historical_conflicts.add(BASE+2*H)
        with self.assertRaisesRegex(ValueError,"conflicted"):
            await runtime._verify_and_write(self.importer,self.saved)
        self.importer._import.assert_not_called()
    async def test_live_drain_does_not_advance_pending_tail(self):
        await self.importer._drain(BASE+10*H)
        self.importer._import.assert_not_called()

    async def test_backup_failure_never_prepares_or_writes(self):
        self.importer._native_repair={}
        self.importer._historical_pulses={}
        scenario=NativeReconciliationTests()
        scenario.setUp()
        self.importer._historical_pulses=scenario.pulses
        entry=SimpleNamespace(entry_id="meter",options={})
        manager=SimpleNamespace(_backup=AsyncMock(side_effect=ValueError("No Recorder backup")),
                                _verify_prior_backup=AsyncMock())
        self.hass.config_entries=SimpleNamespace(async_get_entry=lambda key:entry)
        self.hass.data={"palpulse":{"meter":self.importer},"palpulse_migration":{"meter":manager}}
        with patch.object(runtime,"_other_work",AsyncMock(return_value=False)), patch.object(runtime,"collection_ready",return_value=True):
            await runtime.reconcile(self.importer)
        manager._backup.assert_awaited_once()
        manager._verify_prior_backup.assert_not_awaited()
        self.importer._import.assert_not_called()
        self.assertEqual(self.importer._native_repair,{})
        self.assertIn("No Recorder backup",self.importer._native_repair_error)
    async def test_automatic_recovery_gates_writes_on_verified_backup(self):
        scenario=NativeReconciliationTests()
        scenario.setUp()
        self.importer._native_repair={}
        self.importer._historical_pulses=scenario.pulses
        entry=SimpleNamespace(entry_id="meter",options={})
        manager=SimpleNamespace(_backup=AsyncMock(return_value="backup"),
                                _verify_prior_backup=AsyncMock())
        self.hass.config_entries=SimpleNamespace(async_get_entry=lambda key:entry)
        self.hass.data={"palpulse":{"meter":self.importer},"palpulse_migration":{"meter":manager}}
        original=self.importer._import.side_effect
        async def write(rows):
            manager._verify_prior_backup.assert_awaited_once_with("backup")
            self.assertIn(self.persisted[-1]["native_repair"]["status"],("prepared","writing"))
            await original(rows)
        self.importer._import.side_effect=write
        with patch.object(runtime,"_other_work",AsyncMock(return_value=False)), patch.object(runtime,"_cost",AsyncMock()), patch.object(runtime,"collection_ready",return_value=True):
            await runtime.reconcile(self.importer)
        self.assertEqual(self.importer._native_repair["status"],"complete")
        self.assertAlmostEqual(self.importer._native_repair["plan"]["added_kwh"],1.8684375)
        self.assertEqual(self.importer._native_repair["backup_id"],"backup")

    async def test_completed_b5_energy_repair_resumes_real_cost_worker(self):
        from custom_components.palpulse import cost_reconcile_runtime as cost_runtime
        from datetime import datetime
        from zoneinfo import ZoneInfo
        # Match the persisted b5 state after a successful energy repair and
        # the failed pricing import. Exercise _cost itself, not a mock of it.
        await runtime._verify_and_write(self.importer,self.saved)
        self.importer._import.reset_mock()
        self.saved["cost_status"]="Cost correction deferred: cannot import name CONF_PRICING_MODE"
        entry=SimpleNamespace(entry_id="meter",options={"pricing_mode":"custom_time_of_use"})
        self.hass.data={"palpulse":{"meter":self.importer},"palpulse_cost":{"meter":object()}}
        self.hass.config_entries=SimpleNamespace(async_get_entry=lambda key:entry)
        start=BASE+2*H
        plan={"repair_safe":True,"missing_energy_hours":0,"retained_hours":0,
              "free_uncertain_dates":[],"start_utc":start,"end_utc":start+H,
              "anchor_utc":start-H,"anchor_sum":10.0,"digest":"a"*64,
              "rows":[{"start":start,"source":"recorded_sum","kwh":.8884375,
                       "date":"2026-12-25","old_sum":None,"increment":.31}]}
        with patch.object(runtime,"_other_work",AsyncMock(return_value=False)), patch.object(cost_runtime,"preview_cost_reconciliation",AsyncMock(return_value=plan)) as preview, patch.object(cost_runtime,"apply_cost_reconciliation",AsyncMock(return_value={"applied":True})) as apply:
            await runtime.reconcile(self.importer)
        preview.assert_awaited_once()
        apply.assert_awaited_once_with(self.hass,entry,"2026-12-25",datetime.now(ZoneInfo("Australia/Melbourne")).date().isoformat(),"a"*64,automatic_native=True,automatic_end_utc=start+H)
        self.importer._import.assert_not_called()
        self.assertEqual(self.saved["status"],"complete")
        self.assertEqual(self.saved["cost_days"],[])
        self.assertEqual(self.saved["cost_status"],"Cost reconciliation verified")
        self.assertAlmostEqual(self.saved["plan"]["added_kwh"],1.8684375)

    async def test_cost_disabled_keeps_completed_energy(self):
        await runtime._verify_and_write(self.importer,self.saved)
        self.hass.data={}
        entry=SimpleNamespace(entry_id="meter",options={})
        await runtime._cost(self.importer,entry,self.saved)
        self.assertEqual(self.saved["status"],"complete")
        self.assertEqual(self.saved["cost_days"],[])
        self.assertEqual(self.saved["cost_status"],"PalPulse custom pricing not enabled")

    async def test_cost_worker_refuses_unverified_native_amount(self):
        from custom_components.palpulse import cost_reconcile_runtime as cost_runtime
        await runtime._verify_and_write(self.importer,self.saved)
        entry=SimpleNamespace(entry_id="meter",options={"pricing_mode":"custom_time_of_use"})
        self.hass.data={"palpulse_cost":{"meter":object()}}
        start=BASE+2*H
        plan={"repair_safe":True,"missing_energy_hours":0,"retained_hours":0,
              "free_uncertain_dates":[],"start_utc":start,"end_utc":start+H,
              "anchor_utc":start-H,"anchor_sum":10.0,"digest":"b"*64,
              "rows":[{"start":start,"source":"recorded_sum","kwh":.9,
                       "date":"2026-12-25","old_sum":None,"increment":.31}]}
        with patch.object(runtime,"_other_work",AsyncMock(return_value=False)), patch.object(cost_runtime,"preview_cost_reconciliation",AsyncMock(return_value=plan)), patch.object(cost_runtime,"apply_cost_reconciliation",AsyncMock()) as apply:
            with self.assertRaisesRegex(ValueError,"independently verified native energy"):
                await runtime._cost(self.importer,entry,self.saved)
            apply.assert_not_awaited()
        self.assertTrue(self.saved["cost_days"])

    async def test_collection_does_not_create_backup(self):
        scenario=NativeReconciliationTests()
        scenario.setUp()
        self.importer._native_repair={}
        self.importer._historical_pulses=scenario.pulses
        entry=SimpleNamespace(entry_id="meter",options={})
        manager=SimpleNamespace(_backup=AsyncMock(),_verify_prior_backup=AsyncMock())
        self.hass.config_entries=SimpleNamespace(async_get_entry=lambda key:entry)
        self.hass.data={"palpulse":{"meter":self.importer},"palpulse_migration":{"meter":manager}}
        with patch.object(runtime,"_other_work",AsyncMock(return_value=False)):
            await runtime.reconcile(self.importer)
        manager._backup.assert_not_awaited()
        self.importer._import.assert_not_called()
        self.assertEqual(self.importer._native_recovery_control["activity"][-1]["status"],"collecting")
        self.assertIn("native_recovery_control",self.persisted[-1])

class RecoverySchedulingTests(unittest.TestCase):
    def test_collection_is_bounded_and_tail_independent(self):
        from custom_components.palpulse.recovery_activity import candidate_key,collection_ready
        scenario=NativeReconciliationTests()
        scenario.setUp()
        plan=scenario.plan()
        key=candidate_key(plan)
        plan["tail"].append({"start":BASE+7*H})
        self.assertEqual(candidate_key(plan),key)
        state={}
        self.assertFalse(collection_ready(state,key,1000))
        self.assertFalse(collection_ready(state,"changed",2000))
        self.assertTrue(collection_ready(state,"changed",3800))
        state={}
        self.assertFalse(collection_ready(state,key,1000))
        self.assertFalse(collection_ready(state,"a",3000))
        self.assertFalse(collection_ready(state,"b",5000))
        self.assertTrue(collection_ready(state,"c",8200))
    def test_retry_backoff_and_changed_evidence(self):
        from custom_components.palpulse.recovery_activity import record_failure,retry_allowed
        state={}
        record_failure(state,"energy","same",1000,"backup failed")
        self.assertFalse(retry_allowed(state,"energy","same",1899))
        self.assertTrue(retry_allowed(state,"energy","new",1001))
        self.assertTrue(retry_allowed(state,"energy","same",1900))
        record_failure(state,"energy","same",1900,"backup failed")
        self.assertFalse(retry_allowed(state,"energy","same",3699))
        self.assertTrue(retry_allowed(state,"energy","same",3700))

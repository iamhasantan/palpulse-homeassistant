import unittest
import test_importer
from datetime import datetime
from zoneinfo import ZoneInfo
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from custom_components.palpulse.measurement_integrity import (
    low_pulse_intervals, device_sources, device_intervals, merge_incidents,
    evidence, annotate_overview)
from custom_components.palpulse import measurement_integrity_runtime as runtime
from custom_components.palpulse.overview import build_overview

BASE=1798441200
CAL=3200

def example():
    # Original five-minute counts from the reported Dec 28 incident.
    blocks=[865,868,857,854,788,11,0,0,0,0,0,0,0,1,0,1,3,0,1,0,0,0,128,867]
    return {BASE+i*300+j*60:n//5+int(j<n%5) for i,n in enumerate(blocks) for j in range(5)}

class MeasurementTests(unittest.TestCase):
    def test_real_incident_and_return(self):
        obs=low_pulse_intervals(example(),CAL,BASE+3*3600)
        self.assertEqual(len(obs),1)
        self.assertEqual(obs[0]["start"],BASE+1800)
        self.assertEqual(obs[0]["end"],BASE+6600)
        self.assertEqual(obs[0]["status"],"activity_returned")
        self.assertEqual(obs[0]["pulses"],6)
        self.assertEqual(obs[0]["observed_minutes"],80)
    def test_zero_without_baseline_and_incomplete_blocks(self):
        p={BASE+i*60:0 for i in range(60)}
        self.assertEqual(low_pulse_intervals(p,CAL,BASE+3600),[])
        p=example()
        for t in range(BASE+1800,BASE+6600,600):
            p.pop(t)
        self.assertEqual(low_pulse_intervals(p,CAL,BASE+3*3600),[])
    def test_ongoing_and_restart_dedup(self):
        p={t:v for t,v in example().items() if t<BASE+3600}
        obs=low_pulse_intervals(p,CAL,BASE+3600)
        self.assertEqual(obs[0]["status"],"ongoing")
        old=merge_incidents([],obs,BASE+3600)
        old[0]["notified"]=True
        finished=low_pulse_intervals(example(),CAL,BASE+7200,old)
        new=merge_incidents(old,finished,BASE+7200)
        self.assertEqual(len(new),1)
        self.assertEqual(new[0]["id"],old[0]["id"])
        self.assertTrue(new[0]["notified"])
        self.assertEqual(new[0]["status"],"activity_returned")
        self.assertEqual(new,merge_incidents(new,finished,BASE+7300))
    def test_device_topology_and_duplicates(self):
        grid="palpulse:meter"
        prefs={"energy_sources":[{"type":"grid","stat_energy_from":grid}],"device_consumption":[
            {"stat_consumption":"sensor.parent"},{"stat_consumption":"sensor.child","included_in_stat":"sensor.parent"},
            {"stat_consumption":"sensor.dupe"},{"stat_consumption":"sensor.dupe"},{"stat_consumption":grid}]}
        self.assertEqual(device_sources(prefs,grid)[0],["sensor.parent"])
        prefs["energy_sources"].append({"type":"solar"})
        self.assertEqual(device_sources(prefs,grid)[0],[])
    def test_device_excess_needs_adjacent_sums_and_native_hour(self):
        h=BASE+3600
        series={"sensor.device":[{"start":BASE,"sum":10},{"start":h,"sum":11.2}]}
        now=h+3600+8100
        obs=device_intervals(example(),CAL,now,series)
        self.assertEqual(len(obs),1)
        self.assertAlmostEqual(obs[0]["hours"][0]["native_kwh"],.3128125)
        self.assertEqual(device_intervals(example(),CAL,h+3600,series),[])
        self.assertEqual(device_intervals(example(),CAL,now,{"sensor.device":[{"start":h,"sum":11.2}]}),[])
        p=example();p.pop(h)
        self.assertEqual(device_intervals(p,CAL,now,series),[])
    def test_conflicting_live_evidence_excluded(self):
        p=example()
        self.assertNotIn(BASE,evidence(p,{BASE:SimpleNamespace(pulses=9999)},set(),BASE+7200))
    def test_overview_marks_period_without_rewriting_total(self):
        zone="Australia/Melbourne"
        now=int(datetime(2026,12,28,23,tzinfo=ZoneInfo(zone)).timestamp())
        o=build_overview([],[],now,zone)
        o["today_energy"]["value"]=42.03
        o["estimated_month_cost"]=99
        o["forecast_days"]=27
        o["energy_change"]=12.5
        o["cost_change"]=-5
        annotate_overview(o,[{"start":BASE+1800,"end":BASE+6600}])
        self.assertTrue(o["today_energy"]["suspect"])
        self.assertEqual(o["today_energy"]["value"],42.03)
        self.assertEqual(o["estimated_month_cost"],99)
        self.assertEqual(o["forecast_days"],27)
        self.assertEqual(o["energy_change"],12.5)
        self.assertEqual(o["cost_change"],-5)
        self.assertTrue(o["forecast_suspect"])
        self.assertTrue(o["comparison_suspect"])
        missing=build_overview([],[],now,zone)
        annotate_overview(missing,[{"start":BASE+1800,"end":BASE+6600}])
        self.assertIsNone(missing["estimated_month_cost"])
        self.assertIsNone(missing["energy_change"])
        self.assertTrue(any(r["suspect"] for r in o["hourly"]))

class RuntimeTests(unittest.IsolatedAsyncioTestCase):
    async def test_periodic_scan_notification_dedup_no_recorder_writes(self):
        services=SimpleNamespace(has_service=lambda *_:True,async_call=AsyncMock())
        hass=SimpleNamespace(services=services)
        importer=test_importer.palpulse.PalPulseImporter(hass,test_importer.MAC)
        importer._calibration=CAL
        importer._historical_pulses=example()
        importer._import=AsyncMock()
        with patch.object(runtime.time,"time",return_value=BASE+3*3600), patch.object(runtime,"_device_series",AsyncMock(return_value=({},"No devices"))):
            await runtime.scan(importer)
            await runtime.scan(importer)
            self.assertEqual(len(importer._measurement_integrity["incidents"]),1)
            services.async_call.assert_awaited_once()
            importer._import.assert_not_awaited()
            restored=test_importer.palpulse.PalPulseImporter(hass,test_importer.MAC)
            await restored.async_load()
            await runtime.scan(restored)
            services.async_call.assert_awaited_once()

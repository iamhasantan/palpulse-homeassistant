import unittest
import test_importer
from datetime import datetime, timezone, timedelta
from zoneinfo import ZoneInfo
from custom_components.palpulse.overview import build_overview, overview_bounds, midnight

ZONE="Australia/Melbourne"
class OverviewTests(unittest.TestCase):
    def fixture(self,now):
        first,end=overview_bounds(now,ZONE)
        rows=[{"start":s,"sum":i*.5} for i,s in enumerate(range(first,end,3600))]
        return rows
    def test_complete_today_month_and_forecast(self):
        now=int(datetime(2026,12,28,14,tzinfo=ZoneInfo(ZONE)).timestamp())
        rows=self.fixture(now)
        out=build_overview(rows,rows,now,ZONE,cost_enabled=True)
        self.assertEqual(out["today_energy"]["value"],7)
        self.assertTrue(out["today_energy"]["complete"])
        self.assertEqual(out["month_energy"]["value"],27*12+7)
        self.assertEqual(out["estimated_month_cost"],31*12)
        self.assertEqual(out["energy_change"],0)
        self.assertEqual(len(out["hourly"]),24)
        self.assertEqual(len(out["daily"]),30)
    def test_gap_does_not_assign_multi_hour_delta(self):
        now=int(datetime(2026,12,28,14,tzinfo=ZoneInfo(ZONE)).timestamp())
        rows=self.fixture(now)
        gap=now-7200
        rows=[r for r in rows if r["start"]!=gap]
        out=build_overview(rows,rows,now,ZONE,cost_enabled=True)
        self.assertFalse(out["today_energy"]["complete"])
        self.assertEqual(out["today_energy"]["value"],6)
        self.assertIsNone(out["hourly"][-2]["energy"])
        self.assertIsNone(out["hourly"][-1]["energy"])
        self.assertIsNone(out["energy_change"])
    def test_forecast_survives_missing_month_hour(self):
        now=int(datetime(2026,12,31,14,tzinfo=ZoneInfo(ZONE)).timestamp())
        gap=int(datetime(2026,12,10,13,tzinfo=ZoneInfo(ZONE)).timestamp())
        rows=[r for r in self.fixture(now) if r["start"]!=gap]
        out=build_overview(rows,rows,now,ZONE,cost_enabled=True)
        self.assertFalse(out["month_cost"]["complete"])
        self.assertEqual(out["forecast_days"],29)
        self.assertEqual(out["forecast_month_elapsed_days"],30)
        self.assertEqual(out["forecast_basis"],"month")
        self.assertTrue(out["forecast_partial"])
        self.assertEqual(out["estimated_month_cost"],31*12)
        self.assertEqual(out["month_cost"]["recorded"],30*24+14-2)
    def test_early_month_uses_recent_complete_days(self):
        now=int(datetime(2027,1,2,10,tzinfo=ZoneInfo(ZONE)).timestamp())
        rows=self.fixture(now)
        out=build_overview(rows,rows,now,ZONE,cost_enabled=True)
        self.assertEqual(out["forecast_month_days"],1)
        self.assertEqual(out["forecast_days"],30)
        self.assertEqual(out["forecast_basis"],"recent_30_days")
        self.assertTrue(out["forecast_partial"])
        self.assertEqual(out["estimated_month_cost"],31*12)
    def test_insufficient_days_are_counted_not_assumed_zero(self):
        now=int(datetime(2026,12,31,14,tzinfo=ZoneInfo(ZONE)).timestamp())
        first=midnight(datetime(2026,12,25).date(),ZoneInfo(ZONE))-3600
        rows=[r for r in self.fixture(now) if r["start"]>=first]
        out=build_overview(rows,rows,now,ZONE,cost_enabled=True)
        self.assertEqual(out["forecast_days_available"],6)
        self.assertIsNone(out["estimated_month_cost"])
        self.assertEqual(out["forecast_status"],"insufficient_days")
    def test_seven_complete_days_and_zero_cost_are_valid(self):
        now=int(datetime(2026,12,31,14,tzinfo=ZoneInfo(ZONE)).timestamp())
        first=midnight(datetime(2026,12,24).date(),ZoneInfo(ZONE))-3600
        rows=[{**r,"sum":0} for r in self.fixture(now) if r["start"]>=first]
        out=build_overview(rows,rows,now,ZONE,cost_enabled=True)
        self.assertEqual(out["forecast_days"],7)
        self.assertEqual(out["estimated_month_cost"],0)
        self.assertTrue(out["forecast_partial"])
    def test_cost_disabled_is_not_zero_and_no_forecast(self):
        now=int(datetime(2026,12,2,10,tzinfo=ZoneInfo(ZONE)).timestamp())
        rows=self.fixture(now)
        out=build_overview(rows,rows,now,ZONE)
        self.assertIsNone(out["today_cost"]["value"])
        self.assertIsNone(out["estimated_month_cost"])
    def test_dst_day_and_missing_anchor(self):
        now=int(datetime(2026,10,5,0,tzinfo=ZoneInfo(ZONE)).timestamp())
        rows=self.fixture(now)
        out=build_overview(rows,[],now,ZONE)
        self.assertEqual(out["daily"][-2]["expected"],23)
        self.assertEqual(out["daily"][-2]["energy"],11.5)
        self.assertIsNone(out["today_energy"]["value"])
        self.assertIsNone(build_overview([{"start":now-3600,"sum":123}],[],now,ZONE)["hourly"][-1]["energy"])
    def test_fractional_local_midnight_not_guessed(self):
        now=int(datetime(2026,12,28,14,tzinfo=ZoneInfo("Australia/Adelaide")).timestamp())
        first,end=overview_bounds(now,"Australia/Adelaide")
        rows=[{"start":s,"sum":i*.5} for i,s in enumerate(range(first,end,3600))]
        out=build_overview(rows,rows,now,"Australia/Adelaide",cost_enabled=True)
        self.assertIsNone(out["today_energy"]["value"])
        self.assertIsNone(out["estimated_month_cost"])

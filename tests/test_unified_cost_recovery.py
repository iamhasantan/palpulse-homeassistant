"""Overlapping journal, missing backup and moving checkpoint regressions."""
from __future__ import annotations

import asyncio
from copy import deepcopy
from datetime import date, datetime
import importlib
import types
import unittest
from unittest.mock import AsyncMock, patch
from zoneinfo import ZoneInfo

import test_importer as base

runtime = importlib.import_module("custom_components.palpulse.unified_cost_recovery")
planner = importlib.import_module("custom_components.palpulse.unified_cost_plan")
tariffs = importlib.import_module("custom_components.palpulse.tariff_history")
missing = importlib.import_module("custom_components.palpulse.missing_cost_repair")
HOUR = 3600
ZONE = ZoneInfo("Australia/Melbourne")
MAC = base.MAC


class FakeStore:
    values = {}

    def __init__(self, hass, version, key):
        self.key = key

    async def async_load(self):
        return deepcopy(self.values.get(self.key))

    async def async_save(self, value):
        self.values[self.key] = deepcopy(value)


class RecoveryTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        FakeStore.values.clear()
        self.first = int(datetime(2026, 11, 10, tzinfo=ZONE).timestamp())
        self.cut = self.first + 24 * HOUR
        self.last = self.cut + 3 * HOUR
        self.energy_id = f"palpulse:powerpal_{MAC}_energy"
        self.cost_id = f"palpulse:powerpal_{MAC}_cost"
        self.energy = {
            self.first + i*HOUR: {
                "start": self.first+i*HOUR, "sum": 200+i, "state": 100+i,
                "change": 1.0,
            } for i in range(-1, 28)
        }
        self.costs = {}
        self.anchor = 10.0
        def put(stamp, value):
            self.costs[stamp] = {"start": stamp, "sum": value, "state": value}
        put(self.first-HOUR, self.anchor)
        # Old historical costs undercharged by 10c per hour. The live tail is
        # already correctly priced and must only get a cumulative offset.
        originals = {}
        for i in range(24):
            stamp = self.first+i*HOUR
            originals[stamp] = round(10.0+(i+1)*.1, 9)
            if i != 10:
                put(stamp, originals[stamp])
        # One old repair touched first 12 rows; the second changed overlapping
        # rows and was interrupted after a write but before a journal update.
        first_rows, second_rows = [], []
        for i in range(16):
            stamp = self.first+i*HOUR
            old = originals[stamp] if i != 10 else None
            target = round(11.0+(i+1)*.2, 9)
            first_rows.append({
                "start": stamp, "old_sum": old, "old_state": old,
                "new_sum": target, "new_state": target,
            })
            if i < 12 and i != 10:
                put(stamp, target)
        for i in range(8, 24):
            stamp = self.first+i*HOUR
            existing = self.costs.get(stamp)
            old = existing["sum"] if existing else None
            target = round(11.5+(i+1)*.2, 9)
            second_rows.append({
                "start": stamp, "old_sum": old, "old_state": old,
                "new_sum": target, "new_state": target,
            })
            if i in (8, 9, 11, 12):
                put(stamp, target)
        boundary = originals[self.cut-HOUR]
        for i in range(4):
            put(self.cut+i*HOUR, round(boundary+1+(i+1)*.2, 9))
        self.journals = {
            "cost_reconcile": {
                "status": "writing", "backup_id": "deleted-original",
                "rows_committed": 12, "plan": {
                    "start_utc": self.first, "end_utc": self.first+16*HOUR,
                    "anchor_utc": self.first-HOUR, "anchor_sum": self.anchor,
                    "rows": first_rows,
                },
            },
            "missing_cost_repair": {
                "status": "writing", "backup_id": "old-available",
                "rows_committed": 3, "legacy_superseded_on_complete": True,
                "plan": {
                    "start_utc": self.first+8*HOUR, "end_utc": self.cut,
                    "anchor_utc": self.first+7*HOUR,
                    "anchor_sum": first_rows[7]["new_sum"],
                    "anchor_state": first_rows[7]["new_state"],
                    "rows": second_rows,
                },
            },
        }
        for kind, value in self.journals.items():
            FakeStore.values[f"palpulse_{kind}_{MAC}"] = deepcopy(value)
        options = {
            "pricing_mode": "custom_flat", "flat_cents_per_kwh": 20,
            "daily_supply_cents": 100,
        }
        versions = tariffs.upsert_tariff_version(
            [], "2026-11-10", options, ZONE.key, today=date(2026, 11, 14),
        )
        self.entry = types.SimpleNamespace(
            entry_id="test", data={"meter_mac": MAC},
            options=dict(options, tariff_versions=versions),
        )
        self.importer = types.SimpleNamespace(
            mac=MAC, statistic_id=self.energy_id, _lock=asyncio.Lock(),
        )
        self.writer = types.SimpleNamespace(
            statistic_id=self.cost_id, _lock=asyncio.Lock(),
            _last_hour=self.last, _sum=self.costs[self.last]["sum"],
            _pending=[], _unpriced_hours={self.first+10*HOUR},
            _error=None, _recorder_conflict=None,
            _store=FakeStore(None, 1, "writer"),
        )
        self.writer._snapshot = lambda: {
            "last_hour": self.writer._last_hour, "sum": self.writer._sum,
            "unpriced_hours": sorted(self.writer._unpriced_hours),
        }
        self.manager = types.SimpleNamespace(
            busy=False, _backup=AsyncMock(return_value="new-verified"),
            _verify_prior_backup=AsyncMock(),
        )
        self.hass = types.SimpleNamespace(
            config=types.SimpleNamespace(time_zone=ZONE.key),
            data={"palpulse": {"test": self.importer},
                  "palpulse_cost": {"test": self.writer},
                  "palpulse_migration": {"test": self.manager}},
        )
        self.write_calls = 0
        self.crash = False

        async def read(hass, ids, start, end):
            tables = {self.energy_id: self.energy, self.cost_id: self.costs}
            return {k: [deepcopy(r) for s, r in sorted(tables[k].items())
                        if start <= s < end] for k in ids}

        def write(hass, meta, rows):
            self.assertEqual(meta["statistic_id"], self.cost_id)
            self.write_calls += 1
            for row in rows:
                stamp = int(row["start"].timestamp())
                self.costs[stamp] = {
                    "start": stamp, "sum": row["sum"], "state": row["state"],
                }
                if self.crash:
                    self.crash = False
                    raise RuntimeError("simulated crash after first upsert")

        for p in [
            patch.object(runtime, "Store", FakeStore),
            patch.object(missing, "Store", FakeStore),
            patch.object(runtime, "_read", read),
            patch.object(runtime, "get_instance", lambda h: types.SimpleNamespace(
                async_block_till_done=AsyncMock(),
            )),
            patch.object(runtime, "async_add_external_statistics", write),
        ]:
            p.start()
            self.addCleanup(p.stop)

    async def test_overlapping_recovery_missing_original_and_advanced_checkpoint(self):
        before = deepcopy(self.costs)
        energy = deepcopy(self.energy)
        preview = await missing.preview(self.hass, self.entry)
        self.assertTrue(preview["unified"])
        self.assertEqual(preview["historical_rows"], 24)
        self.assertEqual(preview["tail_rows"], 4)
        self.assertEqual(preview["missing_hours"], 1)
        self.assertEqual(self.costs, before)
        self.manager._backup.assert_not_awaited()
        result = await missing.apply(self.hass, self.entry, confirm=True, digest=preview["digest"])
        self.assertTrue(result["applied"])
        self.assertEqual(self.manager._verify_prior_backup.await_args_list[0].args, ("new-verified",))
        self.assertAlmostEqual(self.writer._sum, 17.6)
        self.assertEqual(self.writer._last_hour, self.last)
        self.assertFalse(self.writer._unpriced_hours)
        self.assertEqual(self.energy, energy)
        self.assertAlmostEqual(self.costs[self.cut]["sum"]-self.costs[self.cut-HOUR]["sum"], 1.2)
        for i in range(1, 4):
            self.assertAlmostEqual(
                self.costs[self.cut+i*HOUR]["sum"]-self.costs[self.cut+(i-1)*HOUR]["sum"],
                .2,
            )
        for kind, old in self.journals.items():
            saved = FakeStore.values[f"palpulse_{kind}_{MAC}"]
            self.assertEqual(saved["status"], "superseded")
            self.assertEqual(saved["backup_id"], old["backup_id"])
            self.assertEqual(saved["plan"], old["plan"])
        self.assertFalse(await runtime.active_recovery(self.hass, MAC))

    async def test_crash_after_uncheckpointed_write_is_idempotent(self):
        preview = await runtime.preview(self.hass, self.entry)
        self.crash = True
        with self.assertRaisesRegex(RuntimeError, "simulated crash"):
            await runtime.apply(self.hass, self.entry, confirm=True, expected_digest=preview["digest"])
        self.assertTrue(await runtime.active_recovery(self.hass, MAC))
        self.assertEqual(FakeStore.values[f"palpulse_unified_cost_recovery_{MAC}"]["rows_committed"], 0)
        report = await runtime.preview(self.hass, self.entry)
        self.assertEqual(report["status"], "resume_required")
        result = await runtime.apply(self.hass, self.entry, confirm=True, expected_digest=report["digest"])
        self.assertTrue(result["applied"])
        self.assertAlmostEqual(self.writer._sum, 17.6)
        self.manager._backup.assert_awaited_once()

    async def test_unexpected_cost_rejected_without_backup(self):
        self.costs[self.first+8*HOUR]["sum"] += .03
        with self.assertRaisesRegex(ValueError, "Unexpected monetary row"):
            await runtime.preview(self.hass, self.entry)
        self.manager._backup.assert_not_awaited()
        self.assertEqual(self.write_calls, 0)

    async def test_missing_energy_blocks_uncertain_pricing(self):
        del self.energy[self.first+8*HOUR]
        with self.assertRaises(ValueError):
            await runtime.preview(self.hass, self.entry)
        self.assertEqual(self.write_calls, 0)

    async def test_first_live_tail_must_match_original_boundary(self):
        self.costs[self.cut]["sum"] += .01
        self.costs[self.cut]["state"] += .01
        with self.assertRaisesRegex(ValueError, "First live-tail charge"):
            await runtime.preview(self.hass, self.entry)
        self.assertEqual(self.write_calls, 0)

    async def test_backup_failure_no_writes(self):
        preview = await runtime.preview(self.hass, self.entry)
        self.manager._verify_prior_backup.side_effect = ValueError("backup not available")
        with self.assertRaisesRegex(ValueError, "backup not available"):
            await runtime.apply(self.hass, self.entry, confirm=True, expected_digest=preview["digest"])
        self.assertEqual(self.write_calls, 0)
        self.assertFalse(await runtime.active_recovery(self.hass, MAC))

    async def test_changed_energy_during_backup_no_writes(self):
        preview = await runtime.preview(self.hass, self.entry)
        async def mutate(reason):
            self.energy[self.first+3*HOUR]["state"] += .25
            return "new-verified"
        self.manager._backup.side_effect = mutate
        with self.assertRaises(ValueError):
            await runtime.apply(self.hass, self.entry, confirm=True, expected_digest=preview["digest"])
        self.assertEqual(self.write_calls, 0)
        self.assertFalse(await runtime.active_recovery(self.hass, MAC))

    async def test_automatic_attempt_does_not_approve_overlapping_repairs(self):
        with self.assertRaisesRegex(ValueError, "manual assessment"):
            await missing.apply(self.hass, self.entry, confirm=True, automatic=True)
        self.assertEqual(self.write_calls, 0)
        self.manager._backup.assert_not_awaited()

    async def test_resume_with_new_queued_job_retains_it(self):
        preview = await runtime.preview(self.hass, self.entry)
        self.crash = True
        with self.assertRaises(RuntimeError):
            await runtime.apply(self.hass, self.entry, confirm=True, expected_digest=preview["digest"])
        job = {"start": self.last+HOUR}
        self.writer._pending.append(job)
        report = await runtime.preview(self.hass, self.entry)
        await runtime.apply(self.hass, self.entry, confirm=True, expected_digest=report["digest"])
        self.assertEqual(self.writer._pending, [job])
        self.assertAlmostEqual(self.writer._sum, 17.6)

    async def test_dequeued_import_not_visible_until_later_read(self):
        preview = await runtime.preview(self.hass, self.entry)
        real_read = runtime._read
        real_write = runtime.async_add_external_statistics
        queued = []
        submissions = []
        stale_reads = 0

        def queue_write(hass, metadata, rows):
            submissions.append(tuple(row["start"] for row in rows))
            queued.append((hass, metadata, rows))

        async def delayed_read(hass, ids, start, end):
            nonlocal stale_reads
            # Model the real Recorder race: queue barrier returns, but one
            # read still sees the old committed database, including absent rows.
            result = await real_read(hass, ids, start, end)
            if queued:
                stale_reads += 1
                real_write(*queued.pop(0))
            return result

        with patch.object(runtime, "async_add_external_statistics", queue_write), \
             patch.object(runtime, "_read", delayed_read), \
             patch.object(runtime, "VERIFY_DELAYS", (0, 0, 0)):
            result = await runtime.apply(
                self.hass, self.entry, confirm=True, expected_digest=preview["digest"],
            )
        self.assertTrue(result["applied"])
        self.assertEqual(stale_reads, len(submissions))
        self.assertGreater(stale_reads, 1)
        submitted_hours = [stamp for batch in submissions for stamp in batch]
        self.assertEqual(len(submitted_hours), len(set(submitted_hours)))
        self.assertAlmostEqual(self.writer._sum, 17.6)
        self.manager._backup.assert_awaited_once()

    async def test_verification_timeout_preserves_plan_and_does_not_resubmit(self):
        preview = await runtime.preview(self.hass, self.entry)
        submitted = []
        with patch.object(runtime, "async_add_external_statistics",
                          lambda h, m, rows: submitted.append(rows)), \
             patch.object(runtime, "VERIFY_DELAYS", (0, 0, 0)):
            with self.assertRaisesRegex(ValueError, "verification timed out.*batch 1"):
                await runtime.apply(
                    self.hass, self.entry, confirm=True, expected_digest=preview["digest"],
                )
        self.assertEqual(len(submitted), 1)
        saved = FakeStore.values[f"palpulse_unified_cost_recovery_{MAC}"]
        self.assertEqual(saved["rows_committed"], 0)
        self.assertEqual(saved["plan"]["digest"], preview["digest"])
        self.assertIn("verification timed out", saved["last_error"])
        self.assertTrue(await runtime.active_recovery(self.hass, MAC))
        result = await runtime.preview(self.hass, self.entry)
        self.assertEqual(result["rows_committed"], 0)
        self.assertEqual(result["planned_rows"], 28)

    async def test_unexpected_readback_fails_closed(self):
        preview = await runtime.preview(self.hass, self.entry)
        submitted = []
        def bad_write(hass, metadata, rows):
            submitted.append(rows)
            stamp = int(rows[0]["start"].timestamp())
            self.costs[stamp]["sum"] = 999.0

        with patch.object(runtime, "async_add_external_statistics", bad_write), \
             patch.object(runtime, "VERIFY_DELAYS", (0, 0, 0)):
            with self.assertRaisesRegex(ValueError, "Unexpected Recorder value"):
                await runtime.apply(
                    self.hass, self.entry, confirm=True, expected_digest=preview["digest"],
                )
        self.assertEqual(len(submitted), 1)
        self.assertTrue(await runtime.active_recovery(self.hass, MAC))


if __name__ == "__main__":
    unittest.main()

"""Regression checks for historical energy gap preview, no HA runtime needed."""
import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).parents[1] / "custom_components" / "palpulse"))
from historical_gap import plan_recoverable_gaps, plan_with_native_evidence, next_native_range  # noqa: E402


def row(hour, state, total):
    return {"start": hour * 3600, "state": state, "sum": total}


class HistoricalGapTests(unittest.TestCase):
    def test_isolated_lost_hour_is_counter_verified(self):
        rows = [
            row(0, 10, 100), row(1, 11, 101),
            # Hour 2 missing. Hour 3 only added its own 1 kWh to Recorder.
            row(3, 15, 102), row(4, 16, 103),
        ]
        plans = plan_recoverable_gaps(rows)
        self.assertEqual(len(plans), 1)
        p = plans[0]
        self.assertEqual(p.gap_start, 2 * 3600)
        self.assertAlmostEqual(p.missing_kwh, 3)
        self.assertAlmostEqual(p.inferred_gap_state, 14)
        self.assertAlmostEqual(p.inferred_gap_sum, 104)
        self.assertAlmostEqual(p.adjusted_following_sum, 105)

    def test_refuse_multiple_missing_hours(self):
        self.assertEqual(plan_recoverable_gaps([
            row(0, 10, 100), row(1, 11, 101), row(4, 16, 102),
            row(5, 17, 103),
        ]), [])

    def test_native_two_hour_gap_repaired_newest_first(self):
        rows = [row(0, 10, 100), row(1, 11, 101), row(4, 16, 102), row(5, 17, 103)]
        pulses = {hour * 3600 + minute * 60 + 17: 100 if hour == 2 else 300
                  for hour in (2, 3) for minute in range(60)}
        plans = plan_with_native_evidence(rows, pulses, 6000)
        self.assertEqual(len(plans), 1)
        self.assertEqual(plans[0].gap_start, 3 * 3600)
        self.assertEqual(plans[0].missing_kwh, 3)
        self.assertEqual(plans[0].inferred_gap_state, 15)
        self.assertEqual(plans[0].inferred_gap_sum, 104)
        repaired = [row(0, 10, 100), row(1, 11, 101), row(3, 15, 104),
                    row(4, 16, 105), row(5, 17, 106)]
        self.assertEqual(plan_with_native_evidence(repaired, pulses, 6000)[0].missing_kwh, 1)
        self.assertEqual(plan_with_native_evidence(rows, pulses, 6000, {2 * 3600}), [])
        self.assertEqual(plan_with_native_evidence(rows, pulses, 3000), [])
        del pulses[2 * 3600 + 17]
        self.assertEqual(plan_with_native_evidence(rows, pulses, 6000), [])
        self.assertEqual(next_native_range(rows, pulses, set(), 17, 5 * 3600 + 17), (2 * 3600, 3 * 3600))

    def test_native_diagnostics_explain_counter_disagreement_and_partial_evidence(self):
        rows = [row(0, 10, 100), row(1, 11, 101), row(4, 12, 102), row(5, 13, 103)]
        pulses = {hour * 3600 + minute * 60: 100
                  for hour in (2, 3) for minute in range(60)}
        report = []
        self.assertEqual(plan_with_native_evidence(rows, pulses, 6000, diagnostics=report), [])
        self.assertEqual(report[0]["native_minutes"], {"7200": 60, "10800": 60})
        self.assertEqual(report[0]["native_gap_kwh"], 2)
        self.assertEqual(report[0]["expected_gap_kwh"], 0)
        self.assertEqual(report[0]["difference_kwh"], -2)
        self.assertIn("does not reconcile", report[0]["reason"])
        del pulses[7200]
        report = []
        self.assertEqual(plan_with_native_evidence(rows, pulses, 6000, diagnostics=report), [])
        self.assertEqual(report[0]["native_minutes"]["7200"], 59)
        self.assertIn("Incomplete", report[0]["reason"])
        report = []
        self.assertEqual(plan_with_native_evidence(rows, pulses, 6000, {7200}, diagnostics=report), [])
        self.assertIn("Conflicting", report[0]["reason"])

    def test_refuse_counter_reset(self):
        self.assertEqual(plan_recoverable_gaps([
            row(0, 10, 100), row(1, 11, 101), row(3, 2, 102),
            row(4, 3, 103),
        ]), [])

    def test_refuse_nonconforming_neighbour(self):
        self.assertEqual(plan_recoverable_gaps([
            row(0, 10, 100), row(1, 11, 101), row(3, 15, 102),
            row(4, 16, 104),
        ]), [])

    def test_already_corrected_skipped_hour_not_repaired_twice(self):
        self.assertEqual(plan_recoverable_gaps([
            row(0, 10, 100), row(1, 11, 101), row(3, 15, 105),
            row(4, 16, 106),
        ]), [])

    def test_refuse_negative_or_nonfinite_sum(self):
        self.assertEqual(plan_recoverable_gaps([
            row(0, 10, 100), row(1, 11, 101), row(3, 15, float("nan")),
            row(4, 16, 103),
        ]), [])
        self.assertEqual(plan_recoverable_gaps([
            row(0, 10, 100), row(1, 11, 101), row(3, 15, 100),
            row(4, 16, 102),
        ]), [])

    def test_reject_duplicate_timestamps(self):
        self.assertEqual(plan_recoverable_gaps([
            row(0, 10, 100), row(1, 11, 101), row(3, 15, 102),
            row(3, 15, 102), row(4, 16, 103),
        ]), [])


if __name__ == "__main__":
    unittest.main()

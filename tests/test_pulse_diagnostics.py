import unittest
import test_importer
from custom_components.palpulse.pulse_diagnostics import (
    panel_evidence, capture_incidents, FIELDS, parse_counters, remember_checkpoint, correlate,
    select_recheck, start_recheck, compare_batch,
)

H = 1800000000

class PulseDiagnosticsTests(unittest.TestCase):
    def test_optional_counters(self):
        self.assertIsNone(parse_counters({}))
        data = {"diagnostic_"+k: "12" for k in FIELDS}
        self.assertEqual(parse_counters(data)["disconnects"], 12)
        data["diagnostic_rssi"] = "-65"
        data["diagnostic_battery"] = "255"
        self.assertEqual(parse_counters(data)["rssi"], -65)
        self.assertNotIn("battery",parse_counters(data))
        data["diagnostic_records"] = "-1"
        self.assertIsNone(parse_counters(data))

    def test_capture_retains_context_without_inventing_minutes(self):
        incident = {"kind":"low_pulse","id":"low","start":H,"end":H+1800}
        original = {H-900:5,H:0,H+1800:7}
        samples = [{"at":H,"uptime_ms":100}]
        first = capture_incidents({}, [incident], original, samples, H+1900)
        self.assertEqual(first["low"]["native"], [[t,p] for t,p in sorted(original.items())])
        self.assertFalse(first["low"]["post_window_elapsed"])
        second = capture_incidents(first,[incident],{H+2000:9},[],H+2800)
        self.assertEqual(len(second["low"]["native"]),4)
        self.assertTrue(second["low"]["post_window_elapsed"])
        self.assertEqual(second["low"]["samples"],samples)
        self.assertEqual(capture_incidents(second,[],{},[],H+32*86400),{})

    def test_panel_evidence_is_bounded_and_allowlisted(self):
        s = {"checkpoint_samples": [{"at":H-60,"rssi":-65,"private":"secret"},
                                    {"at":H-8*86400,"battery":99}]}
        result = panel_evidence(s,3200,H)
        self.assertEqual(result["samples"],[{"at":H-60,"rssi":-65}])
        self.assertEqual(result["calibration"],3200)
        self.assertEqual(result["captures"],{})

    def test_correlation_requires_brackets_and_continuous_uptime(self):
        a = {k: 10 for k in FIELDS}
        a["uptime_ms"] = 100000
        b = {**a, "uptime_ms": 3700000, "disconnects": 12}
        samples = remember_checkpoint([], {"received_at": H, "diagnostic": a}, H)
        self.assertIsNone(correlate(samples, H, H+3600))
        samples = remember_checkpoint(samples, {"received_at": H+3600, "diagnostic": b}, H+3600)
        self.assertEqual(correlate(samples, H, H+3600)["disconnects"], 2)
        samples[-1]["uptime_ms"] = 500
        self.assertEqual(correlate(samples,H,H+3600)["status"], "counter discontinuity or reboot")

    def test_recheck_complete_hour_only_and_compare_without_mutation(self):
        original = {H+i*60+5: 0 for i in range(60)}
        incident = {"kind": "low_pulse", "start": H+300, "end": H+1800, "status": "activity_returned"}
        now = H+10000
        self.assertEqual(select_recheck([incident], original, {}, H, H+3600, now), (H,H+3600))
        self.assertIsNone(select_recheck([incident], original, {}, H+1,H+3600,now))
        self.assertIsNone(select_recheck([incident], dict(list(original.items())[:-1]),{},H,H+3600,now))
        checks = {str(H): start_recheck(H,original,now)}
        first = list(original.items())[:30]
        compare_batch(checks,first)
        compare_batch(checks,first)
        self.assertEqual(checks[str(H)]["status"], "awaiting replay")
        compare_batch(checks,list(original.items())[30:])
        self.assertEqual(checks[str(H)]["status"], "matched")
        self.assertIsNone(select_recheck([incident],original,checks,H,H+3600,now+7200))
        checks = {str(H): start_recheck(H,original,now)}
        changed = dict(original)
        changed[H+5] = 9
        compare_batch(checks,list(changed.items()))
        self.assertEqual(checks[str(H)]["status"], "different")
        self.assertEqual(checks[str(H)]["different_minutes"], 1)
        self.assertEqual(original[H+5], 0)

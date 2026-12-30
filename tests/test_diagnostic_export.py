import base64
import io
import json
import unittest
import zipfile
from types import SimpleNamespace

import test_importer
from custom_components.palpulse.diagnostic_export import snapshot, build_zip, safe_rows

NOW = 1800000000

class DiagnosticExportTests(unittest.TestCase):
    def test_archive_is_read_only_and_allowlisted(self):
        secret = "secret-password-mac-sensor.private"
        original = {
            "calibration": 3200, "last_total": 42, "status_message": secret,
            "historical_pulses": {str(NOW-60): 0, str(NOW-8*86400): 9},
            "records": {str(NOW-60): [1,42], str(NOW): [5,47]},
            "historical_conflicts": [NOW-3600],
            "measurement_integrity": {
                "incidents": [{"kind":"device_excess","status":"suspected","start":NOW-3600,
                    "end":NOW,"hours":[{"start":NOW-3600,"largest_devices":{secret:1.2}}]}],
                "rechecks": {str(NOW-3600): {"status":"matched","expected":{str(NOW-3600):2},
                                              "received":{str(NOW-3600):2}}},
                "checkpoint_samples": [{"at":NOW-60,"disconnects":1,"token":secret}],
            },
        }
        importer = SimpleNamespace(_snapshot=lambda: original)
        data = snapshot(importer, {"total_pulses":42,"meter":secret,"diagnostic":{"connections":2}},
                        {"received_count":12,"last_rejection":secret}, {}, NOW)
        result = build_zip(data, {"energy":[{"start":NOW-3600,"sum":42}]},
                           {secret:[{"start":NOW-3600,"sum":1.2,"entity":secret}]},
                           {}, NOW, "2026.12.1", "Australia/Melbourne")
        self.assertTrue(result["filename"].endswith(".zip"))
        with zipfile.ZipFile(io.BytesIO(base64.b64decode(result["base64"]))) as archive:
            self.assertIsNone(archive.testzip())
            self.assertEqual(set(archive.namelist()), {"manifest.json","README.txt",
                "measurement_incidents.json","historical_rechecks.json","firmware_checkpoint.json",
                "ledger.json","native_minutes.csv","recorder_hourly.json","device_hourly.json","incident_captures.json"})
            self.assertNotIn(secret.encode(), b"".join(archive.read(n) for n in archive.namelist()))
            self.assertIn(f",{NOW-60},0,1,42", archive.read("native_minutes.csv").decode())
            self.assertIn(f",{NOW},,5,47", archive.read("native_minutes.csv").decode())
            self.assertEqual(json.loads(archive.read("device_hourly.json"))["device_001"][0]["sum"],1.2)
            self.assertEqual(json.loads(archive.read("historical_rechecks.json"))[0]["status"],"matched")
        named = build_zip(data, {}, {secret: []}, {}, NOW, "2026.12.1", "UTC", True)
        with zipfile.ZipFile(io.BytesIO(base64.b64decode(named["base64"]))) as archive:
            self.assertEqual(json.loads(archive.read("device_mapping.json")), {"device_001":secret})
        self.assertEqual(original["measurement_integrity"]["incidents"][0]["hours"][0]["largest_devices"][secret],1.2)

    def test_missing_and_nonfinite_recorder_values_are_not_zero(self):
        self.assertEqual(safe_rows([{"start":NOW-3600,"sum":float("nan"),"state":None,
                                     "unrelated":"secret"}],NOW-7200,NOW),
                         [{"start":NOW-3600,"sum":None,"state":None}])

"""Read-only, per-meter troubleshooting bundle. No credentials or full HA logs."""
from __future__ import annotations

import base64
import csv
from datetime import datetime, timezone
import io
from importlib.metadata import PackageNotFoundError, version
import json
import math
from pathlib import Path
import zipfile

from .pulse_diagnostics import FIELDS, OPTIONAL_FIELDS, CAPTURE_MAX_INCIDENTS, CAPTURE_MAX_MINUTES

AGE = 7 * 86400
HOUR = 3600
MAX_ZIP = 2 * 1024 * 1024
VERSION = json.loads(Path(__file__).with_name("manifest.json").read_text(encoding="utf-8"))["version"]


def numbers(data, keys):
    """Allow only numeric values, booleans and null; no arbitrary strings."""
    return {k: v if v is None or isinstance(v, (int, bool)) or
            (isinstance(v, float) and math.isfinite(v)) else None
            for k in keys if k in data for v in (data[k],)}


def choice(value, allowed):
    return value if isinstance(value, str) and value in allowed else "unknown"


def utc(stamp):
    return datetime.fromtimestamp(stamp, timezone.utc).isoformat()


def safe_rows(rows, start, end):
    return [numbers(row, ("start", "sum", "state", "change"))
            for row in rows if isinstance(row.get("start"), (int, float))
            and start <= row["start"] < end][:170]


def snapshot(importer, checkpoint, delivery, history_delivery, now):
    """Call under importer lock. Return a detached allowlisted copy."""
    s = importer._snapshot()
    q = s.get("measurement_integrity") or {}
    cutoff = now - AGE
    aliases = {}
    def alias(sid):
        if sid not in aliases:
            aliases[sid] = f"device_{len(aliases)+1:03d}"
        return aliases[sid]

    incidents = []
    for row in q.get("incidents", [])[-200:]:
        item = numbers(row, ("start", "end", "observed_minutes", "zero_minutes",
                             "pulses", "mean_watts", "baseline_watts", "return_watts",
                             "first_seen", "notified"))
        item["kind"] = choice(row.get("kind"), ("low_pulse", "device_excess"))
        item["status"] = choice(row.get("status"), ("ongoing", "activity_returned",
                                                   "return_unverified", "suspected"))
        item["hours"] = []
        for hour in row.get("hours", [])[-168:]:
            h = numbers(hour, ("start", "native_kwh", "device_kwh", "difference_kwh",
                               "device_count", "configured_count"))
            h["largest_devices"] = {alias(k): v for k,v in
                                    numbers(hour.get("largest_devices", {}), hour.get("largest_devices", {})).items()}
            item["hours"].append(h)
        ctx = row.get("ble_context") or {}
        if ctx:
            item["ble_context"] = {**numbers(ctx, ("from", "to", *FIELDS)),
                                   "status": choice(ctx.get("status"), ("bracketed", "counter discontinuity or reboot"))}
        incidents.append(item)

    checks = []
    for hour, check in sorted(q.get("rechecks", {}).items(), key=lambda pair: int(pair[0])):
        if int(hour) + HOUR < cutoff:
            continue
        item = {"hour": int(hour), **numbers(check, ("requested_at", "different_minutes")),
                "status": choice(check.get("status"), ("awaiting replay", "matched", "different"))}
        for name in ("expected", "received"):
            item[name] = [[int(t), p] for t,p in sorted(check.get(name, {}).items(), key=lambda pair:int(pair[0]))
                          if int(hour) <= int(t) < int(hour)+HOUR and isinstance(p,int) and 0<=p<=65535][:60]
        checks.append(item)

    native = {int(t): p for t,p in s.get("historical_pulses", {}).items() if cutoff<=int(t)<=now}
    pending = {int(t): v[:] for t,v in s.get("records", {}).items() if cutoff<=int(t)<=now}
    pulses = [[t,native.get(t),pending[t][0] if t in pending else None,
               pending[t][1] if t in pending else None] for t in sorted(native.keys() | pending.keys())]
    cp = checkpoint or {}
    cp_fields = ("checkpoint_timestamp", "total_pulses", "ack_timestamp", "ack_total_pulses",
                 "queue_size", "buffer_oldest", "buffer_newest", "ble_connected", "nvs_ready",
                 "checkpoint_dirty", "replay_fault", "reliable_history", "history_events", "received_at")
    delivery_keys = ("received_count", "rejected_count", "last_event_at", "last_valid_at",
                     "accepted_count", "dropped_count", "queue_size", "last_received_at")
    captures = []
    for capture in sorted(q.get("incident_captures", {}).values(), key=lambda r:r["end"])[-CAPTURE_MAX_INCIDENTS:]:
        captures.append({**numbers(capture, ("start","end","captured_until","truncated","post_window_elapsed")),
                         "native": [[t,p] for t,p in capture["native"][:CAPTURE_MAX_MINUTES]
                                    if isinstance(t,int) and isinstance(p,int) and 0<=p<=65535],
                         "samples": [numbers(row, ("at", *FIELDS, *OPTIONAL_FIELDS, *cp_fields))
                                     for row in capture["samples"][:CAPTURE_MAX_MINUTES]]})
    return {
        "captures": captures,
        "ledger": numbers(s, ("calibration", "baseline_pulses", "last_hour", "last_timestamp",
                               "last_total", "halted", "accounted_pulses", "sum_offset",
                               "last_reconciled_at", "gap_count", "sparse_recovered_count",
                               "blocked_hour", "last_event_at", "ack_timestamp", "ack_total",
                               "device_rebase_count")),
        "conflicts": sorted(t for t in s.get("historical_conflicts", []) if t+HOUR>=cutoff),
        "incidents": incidents, "rechecks": checks, "pulses": pulses,
        "samples": [numbers(row, ("at", *FIELDS, *OPTIONAL_FIELDS, *cp_fields)) for row in q.get("checkpoint_samples", [])[-2100:]
                    if row.get("at", 0)>=cutoff],
        "checkpoint": {**numbers(cp, cp_fields), "diagnostic": numbers(cp.get("diagnostic") or {}, (*FIELDS, *OPTIONAL_FIELDS))},
        "checkpoint_delivery": numbers(delivery or {}, delivery_keys),
        "history_delivery": numbers(history_delivery or {}, delivery_keys),
        "last_scan": numbers(q, ("last_checked", "native_minutes")),
        "repair": numbers(s.get("native_repair") or {}, ("rows_verified", "completed_at")),
        "aliases": aliases,  # internal only; never serialized
    }


def build_zip(data, recorder, devices, errors, now, ha_version, tz, include_device_mapping=False):
    """Compress detached data off the event loop; no file system writes."""
    if ha_version is None:
        try:
            ha_version = version("homeassistant")
        except PackageNotFoundError:
            ha_version = "unknown"
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as z:
        def put(name, obj):
            z.writestr(name, json.dumps(obj, indent=2, allow_nan=False))
        put("manifest.json", {"schema": 2, "palpulse_version": VERSION,
             "home_assistant_version": ha_version, "timezone": tz, "generated_utc": utc(now),
             "native_window_start_utc": utc(now-AGE), "scope": "selected meter only",
             "read_errors": errors, "native_rows": len(data["pulses"]),
             "firmware_samples": len(data["samples"]), "rechecks": len(data["rechecks"]),
             "incident_captures": len(data["captures"]), "device_mapping_included": include_device_mapping})
        z.writestr("README.txt", "PalPulse diagnostic export. UTC timestamps are Unix seconds unless labelled otherwise.\n"
                   "Native minutes include original retained and pending records separately; blanks mean unavailable, never zero.\n"
                   "Recorder and device reads occur after the ledger snapshot and may have advanced. Device labels are anonymous within this export.\n"
                   "Firmware checkpoint counters are derived from received measurements, not an independent optical counter.\n"
                   "Matching replay does not prove optical accuracy. Optional firmware samples include bounded raw measurement prefixes, age, RSSI and battery when reported. These are sampled, not a complete packet trace; pre-upgrade telemetry cannot be recovered.\n"
                   "No credentials, meter MAC, full logs, backups or unrelated state included. Device statistic identifiers are included only if explicitly requested. Usage patterns and cost data remain private; review before sharing.\n")
        put("measurement_incidents.json", {"incidents": data["incidents"], "last_scan": data["last_scan"]})
        put("historical_rechecks.json", data["rechecks"])
        put("incident_captures.json", data["captures"])
        put("firmware_checkpoint.json", {"latest": data["checkpoint"], "samples": data["samples"],
              "checkpoint_delivery": data["checkpoint_delivery"], "history_delivery": data["history_delivery"]})
        put("ledger.json", {"counters": data["ledger"], "conflicting_hours": data["conflicts"], "repair": data["repair"]})
        csv_buffer = io.StringIO()
        writer = csv.writer(csv_buffer)
        writer.writerow(("timestamp_utc", "unix_timestamp", "historical_pulses", "pending_pulses", "pending_total_pulses"))
        for stamp, historical, pending, total in data["pulses"]:
            writer.writerow((utc(stamp), stamp, historical, pending, total))
        z.writestr("native_minutes.csv", csv_buffer.getvalue())
        put("recorder_hourly.json", recorder)
        aliases = dict(data["aliases"])
        anonymous = {}
        for sid, rows in sorted(devices.items())[:100]:
            if sid not in aliases:
                aliases[sid] = f"device_{len(aliases)+1:03d}"
            anonymous[aliases[sid]] = safe_rows(rows, (now-AGE)//HOUR*HOUR-HOUR, now//HOUR*HOUR)
        put("device_hourly.json", anonymous)
        if include_device_mapping:
            put("device_mapping.json", {v:k for k,v in aliases.items()})
    raw = out.getvalue()
    if len(raw) > MAX_ZIP:
        raise ValueError("Diagnostic archive exceeds size limit")
    return {"filename": f"palpulse-diagnostics-{datetime.fromtimestamp(now, timezone.utc):%Y%m%d-%H%M%SZ}.zip",
            "base64": base64.b64encode(raw).decode("ascii")}

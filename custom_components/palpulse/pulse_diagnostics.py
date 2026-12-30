"""Bounded diagnostic evidence; never a source of replacement energy."""
from .historical_gap import native_hour_pulses

HOUR = 3600
AGE = 7 * 86400
FIELDS = ("uptime_ms", "connections", "disconnects", "timeouts", "records",
          "zero_records", "invalid_records", "live_packets")


OPTIONAL_FIELDS = {"rssi": (-127, 20), "battery": (0, 100),
                   "history_raw_lo": (0, 2**32-1), "history_raw_hi": (0, 65535),
                   "history_raw_len": (1, 65535), "history_raw_age_ms": (0, 2**32-1),
                   "live_raw_lo": (0, 2**32-1), "live_raw_len": (1, 65535),
                   "live_raw_age_ms": (0, 2**32-1)}
CAPTURE_PAD = 900
CAPTURE_MAX_MINUTES = 720
CAPTURE_MAX_INCIDENTS = 12
CAPTURE_AGE = 30 * 86400


def capture_incidents(previous, incidents, native, samples, now):
    """Retain observed context only; bounded first 12 hours, 12 incidents, 30 days."""
    captures = {k: v for k, v in previous.items() if v["end"] >= now-CAPTURE_AGE}
    for r in incidents:
        if r["kind"] != "low_pulse" or r["end"] < now-AGE:
            continue
        start, end = r["start"]-CAPTURE_PAD, r["end"]+CAPTURE_PAD
        limit = min(end, start+CAPTURE_MAX_MINUTES*60)
        old = captures.get(r["id"], {})
        pulses = {int(t): p for t,p in old.get("native", []) if start<=int(t)<limit}
        pulses.update({t:p for t,p in native.items() if start<=t<limit and t not in pulses})
        telemetry = {s["at"]: s for s in old.get("samples", []) if start<=s["at"]<limit}
        telemetry.update({s["at"]: dict(s) for s in samples if start<=s["at"]<limit})
        captures[r["id"]] = {"start":start,"end":end,"captured_until":limit,
                             "truncated":limit<end,"post_window_elapsed":now>=end,
                             "native":[[t,p] for t,p in sorted(pulses.items())][:CAPTURE_MAX_MINUTES],
                             "samples":[telemetry[t] for t in sorted(telemetry)[:CAPTURE_MAX_MINUTES]]}
    return dict(sorted(captures.items(),key=lambda kv:kv[1]["end"])[-CAPTURE_MAX_INCIDENTS:])


def parse_counters(data):
    """Optional telemetry must not invalidate an otherwise valid checkpoint."""
    try:
        values = {k: int(data["diagnostic_" + k]) for k in FIELDS}
        if not all(0 <= v < 2**32 for v in values.values()):
            return None
        for key, (lo, hi) in OPTIONAL_FIELDS.items():
            try:
                value = int(data["diagnostic_"+key])
                if lo <= value <= hi:
                    values[key] = value
            except (KeyError, ValueError, TypeError, OverflowError):
                pass
        return values
    except (KeyError, ValueError, TypeError, OverflowError):
        return None


def remember_checkpoint(previous, checkpoint, now):
    samples = [s for s in previous if s["at"] >= now - AGE]
    if checkpoint and checkpoint.get("diagnostic") and now - 300 <= checkpoint["received_at"] <= now:
        at = checkpoint["received_at"]
        if not samples or samples[-1]["at"] < at:
            samples.append({"at": at, **checkpoint["diagnostic"], **{
                k: checkpoint[k] for k in ("checkpoint_timestamp", "total_pulses", "ack_timestamp",
                    "ack_total_pulses", "queue_size", "buffer_oldest", "buffer_newest", "ble_connected",
                    "nvs_ready", "checkpoint_dirty", "replay_fault") if k in checkpoint}})
    return samples[-2100:]


def correlate(samples, start, end):
    """Use nearby bracketing samples only; distinguish resets and gaps."""
    before = [s for s in samples if start - 600 <= s["at"] <= start]
    after = [s for s in samples if end <= s["at"] <= end + 600]
    if not before or not after:
        return None
    a, b = before[-1], after[0]
    elapsed = b["at"] - a["at"]
    uptime = (b["uptime_ms"] - a["uptime_ms"]) % 2**32
    if abs(uptime - elapsed * 1000) > 120000 or any(b[k] < a[k] for k in FIELDS[1:]):
        return {"status": "counter discontinuity or reboot", "from": a["at"], "to": b["at"]}
    return {"status": "bracketed", "from": a["at"], "to": b["at"],
            **{k: b[k] - a[k] for k in FIELDS[1:]}}


def select_recheck(incidents, evidence, checks, oldest, newest, now):
    """One full native hour at a time; normal recovery has priority."""
    for incident in sorted(incidents, key=lambda r: r["start"], reverse=True):
        if incident["kind"] != "low_pulse" or incident.get("status") == "ongoing":
            continue
        for hour in range(incident["start"] // HOUR * HOUR,
                          (incident["end"] + HOUR - 1) // HOUR * HOUR, HOUR):
            if hour < max(oldest, now - AGE) or hour + HOUR > newest:
                continue
            if native_hour_pulses(evidence, hour) is None:
                continue
            old = checks.get(str(hour), {})
            if old.get("status") in ("matched", "different") or now - old.get("requested_at", 0) < 3600:
                continue
            return hour, hour + HOUR
    return None


def start_recheck(hour, evidence, now):
    return {"requested_at": now, "status": "awaiting replay",
            "expected": {str(t): p for t, p in evidence.items() if hour <= t < hour + HOUR},
            "received": {}}


def compare_batch(checks, samples):
    """Compare original frozen evidence against received native records."""
    for stamp, pulses in samples:
        check = checks.get(str(stamp // HOUR * HOUR))
        key = str(stamp)
        if not check or check["status"] != "awaiting replay" or key not in check["expected"]:
            continue
        seen = check["received"]
        if key in seen and seen[key] != pulses:
            check["status"] = "different"
            continue
        seen[key] = pulses
        if len(seen) == 60:
            check["different_minutes"] = sum(seen[t] != p for t, p in check["expected"].items())
            check["status"] = "different" if check["different_minutes"] else "matched"
    return checks



def panel_evidence(state, calibration, now):
    """Bounded read-only chart data; no extrapolation or missing-as-zero."""
    def samples(rows, limit):
        return [{k: row[k] for k in ("at", "rssi", "battery", "uptime_ms",
                                    "connections", "disconnects", "timeouts", "ble_connected")
                 if k in row} for row in rows[-limit:]]
    captures = {}
    for key, capture in sorted(state.get("incident_captures", {}).items(),
                               key=lambda item: item[1]["end"])[-CAPTURE_MAX_INCIDENTS:]:
        if capture["end"] < now-CAPTURE_AGE:
            continue
        captures[key] = {"start": capture["start"], "end": capture["end"],
                         "truncated": capture["truncated"],
                         "post_window_elapsed": capture["post_window_elapsed"],
                         "native": capture["native"][:CAPTURE_MAX_MINUTES],
                         "samples": samples(capture["samples"], CAPTURE_MAX_MINUTES)}
    return {"calibration": calibration,
            "samples": samples([s for s in state.get("checkpoint_samples", [])
                                if now-AGE <= s["at"] <= now], 2100),
            "captures": captures}

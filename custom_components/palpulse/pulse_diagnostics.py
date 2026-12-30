"""Bounded diagnostic evidence; never a source of replacement energy."""
from .historical_gap import native_hour_pulses

HOUR = 3600
AGE = 7 * 86400
FIELDS = ("uptime_ms", "connections", "disconnects", "timeouts", "records",
          "zero_records", "invalid_records", "live_packets")


def parse_counters(data):
    """Optional telemetry must not invalidate an otherwise valid checkpoint."""
    try:
        values = {k: int(data["diagnostic_" + k]) for k in FIELDS}
        if not all(0 <= v < 2**32 for v in values.values()):
            return None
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

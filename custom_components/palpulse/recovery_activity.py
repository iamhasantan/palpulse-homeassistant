"""Durable scheduling and audit records for automatic native repairs."""
from __future__ import annotations

import hashlib
import json

QUIET_SECONDS = 1800
MAX_COLLECTION_SECONDS = 7200
MAX_RETRY_SECONDS = 21600
MAX_ACTIVITY = 50

def fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"),
                                    default=str).encode()).hexdigest()

def candidate_key(plan):
    # Ignore the advancing live cumulative tail; only the proven correction
    # itself should restart the collection timer.
    return fingerprint([plan["calibration"], plan["changes"]])

def collection_ready(control, key, now):
    candidate = control.get("candidate") or {}
    if candidate.get("key") != key:
        candidate = {"key":key, "first":candidate.get("first",now), "changed":now}
        control["candidate"] = candidate
    return (now - candidate["changed"] >= QUIET_SECONDS
            or now - candidate["first"] >= MAX_COLLECTION_SECONDS)

def retry_allowed(control, phase, key, now):
    failure = control.get("failures", {}).get(phase) or {}
    return failure.get("key") != key or now >= failure.get("next",0)

def record_failure(control, phase, key, now, reason):
    failures = control.setdefault("failures", {})
    prior = failures.get(phase) or {}
    count = prior.get("attempts",0)+1 if prior.get("key")==key else 1
    failures[phase] = {"key":key,"attempts":count,
                       "next":now+min(MAX_RETRY_SECONDS,900*2**min(count-1,5)),
                       "reason":str(reason)[:300]}

def clear_failure(control, phase):
    control.setdefault("failures", {}).pop(phase,None)

def activity(control, phase, key, now, **fields):
    rows = control.setdefault("activity", [])
    existing = next((r for r in reversed(rows)
                     if r["phase"]==phase and r["key"]==key),None)
    if existing is None:
        existing = {"phase":phase,"key":key,"first_seen":now,"attempts":0}
        rows.append(existing)
    existing.update(fields)
    existing["updated"] = now
    if fields.get("status")=="attempting":
        existing["attempts"]+=1
    control["activity"] = rows[-MAX_ACTIVITY:]

def repair_hours(plan):
    return [{"start":r["start"],"kind":r.get("kind","missing" if r["missing"] else "undercount"),
             "kwh":r["kwh"],"added_kwh":r["add"],
             **({"old_kwh":r["old_kwh"]} if "old_kwh" in r else {})} for r in plan["changes"]]

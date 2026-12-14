"""Pure evidence checks for overlapping, interrupted monetary repairs.

Only the affected local billing days are repriced. Later live charges are
preserved as cumulative differences, after proving the first tail boundary.
Unknown consumption is never turned into a zero charge.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from hashlib import sha256
import json
import math
from zoneinfo import ZoneInfo

from .cost_reconcile_plan import HOUR, build_cost_plan, energy_fingerprint
from .tariff_history import validate_versions

INCOMPLETE = {"prepared", "writing", "verified"}
MAX_HOURS = 100 * 24
EPS = 1e-5


def digest(value):
    return sha256(json.dumps(
        value, sort_keys=True, separators=(",", ":"), allow_nan=False,
    ).encode()).hexdigest()


def same(a, b):
    if a is None or b is None:
        return a is None and b is None
    return (
        math.isfinite(float(a)) and math.isfinite(float(b))
        and math.isclose(float(a), float(b), abs_tol=EPS, rel_tol=0)
    )


def pair(row):
    return (row.get("sum"), row.get("state")) if row is not None else (None, None)


def matches(a, b):
    return same(a[0], b[0]) and same(a[1], b[1])


def index(rows):
    result = {}
    for row in rows:
        stamp = int(row["start"])
        if stamp % HOUR or stamp in result:
            raise ValueError("Duplicate or unaligned Recorder hour")
        result[stamp] = row
    return result


def finite_pair(values):
    return all(v is not None and math.isfinite(float(v)) for v in values)


def scope(journals, zone_name, checkpoint):
    if len(journals) != 2 or any(
        j.get("status") not in INCOMPLETE or not j.get("plan", {}).get("rows")
        or j.get("day_recalculation") for j in journals.values()
    ):
        raise ValueError("Two supported incomplete repair journals are required")
    zone = ZoneInfo(zone_name)
    starts, ends = [], []
    for journal in journals.values():
        plan = journal["plan"]
        first, end = int(plan["start_utc"]), int(plan["end_utc"])
        stamps = [int(row["start"]) for row in plan["rows"]]
        if (first % HOUR or end % HOUR or first >= end or min(stamps) < first
                or len(stamps) != len(set(stamps)) or any(s % HOUR for s in stamps)):
            raise ValueError("Malformed original repair range")
        starts.append(first)
        ends.append(max(end, max(stamps) + HOUR))
    start = int(datetime.fromtimestamp(min(starts), zone).replace(
        hour=0, minute=0, second=0, microsecond=0,
    ).timestamp())
    last_day = datetime.fromtimestamp(max(ends) - 1, zone).date()
    cut = int(datetime.combine(last_day + timedelta(days=1), datetime.min.time(),
                               tzinfo=zone).timestamp())
    if (checkpoint is None or int(checkpoint) % HOUR or cut > int(checkpoint)
            or (int(checkpoint) - start) // HOUR >= MAX_HOURS):
        raise ValueError("Recovery requires completed affected days and a bounded live tail")
    return start, cut, int(checkpoint)


def _known(journals):
    known = {}
    for journal in journals.values():
        for row in journal["plan"]["rows"]:
            stamp = int(row["start"])
            old = (row.get("old_sum"), row.get("old_state"))
            new = (row.get("new_sum"), row.get("new_state"))
            if (old != (None, None) and not finite_pair(old)) or not finite_pair(new):
                raise ValueError(f"Invalid original or target monetary value at UTC {stamp}")
            known.setdefault(stamp, []).extend((old, new))
        for stamp, row in journal.get("rebase_previous_targets", {}).items():
            stamp = int(stamp)
            if stamp not in known or not finite_pair(pair(row)):
                raise ValueError("Invalid earlier repair target")
            known[stamp].append(pair(row))
    return known


def make_plan(journals, energy_rows, cost_rows, versions, zone_name, checkpoint,
              writer_sum, unpriced_hours=()):
    start, cut, checkpoint = scope(journals, zone_name, checkpoint)
    costs, energy = index(cost_rows), index(energy_rows)
    known = _known(journals)
    if any(not any(matches(pair(costs.get(s)), v) for v in values)
           for s, values in known.items()):
        conflict = next(s for s, values in sorted(known.items())
                        if not any(matches(pair(costs.get(s)), v) for v in values))
        raise ValueError(f"Unexpected monetary row at UTC {conflict}; recovery refused")
    for journal in journals.values():
        plan = journal["plan"]
        anchor_stamp = int(plan["anchor_utc"])
        anchor_sum = plan["anchor_sum"]
        anchor_state = plan.get("anchor_state", anchor_sum)
        expected = (anchor_sum, anchor_state)
        evidence = [pair(costs.get(anchor_stamp))] + known.get(anchor_stamp, [])
        if (not finite_pair(expected)
                or not any(matches(expected, item) for item in evidence)):
            raise ValueError(f"Original monetary anchor changed at UTC {anchor_stamp}")
    anchor = pair(costs.get(start - HOUR))
    if not finite_pair(anchor) or not same(*anchor):
        raise ValueError("An adjacent, unshifted monetary anchor is required")
    # Only use an unaffected boundary, not a partially rewritten starting point.
    if start - HOUR in known:
        raise ValueError("The preceding monetary anchor is part of a stopped repair")
    if any(s > checkpoint for s in costs):
        raise ValueError("Recorder contains monetary rows beyond the durable checkpoint")
    live = pair(costs.get(checkpoint))
    if not finite_pair(live) or not matches(live, (writer_sum, writer_sum)):
        raise ValueError("Live Recorder cost and durable writer checkpoint disagree")

    history = validate_versions(versions)
    # Reprice complete affected days and the first later hour. Its independent
    # tariff charge proves which old cumulative boundary the live tail used.
    priced = build_cost_plan(
        [row for s, row in energy.items() if start-HOUR <= s <= cut],
        [row for s, row in costs.items() if start-HOUR <= s <= cut],
        history, start, cut + HOUR, zone_name=zone_name,
    )
    if not priced["repair_safe"]:
        raise ValueError("Historical monetary conflict lacks independent tariff/energy evidence")
    targets = index(priced["rows"])
    unresolved = []
    for s in range(start, cut + HOUR, HOUR):
        target = targets.get(s)
        if target is None:
            if s in costs or s in known or s == cut:
                raise ValueError(f"No independently priceable monetary hour at UTC {s}")
            unresolved.append(s)
            continue
        if target["source"] not in ("verified", "recorded_sum") or s-HOUR not in energy:
            raise ValueError(f"Unverified hourly energy or tariff at UTC {s}; no costs changed")
    if cut not in costs or cut-HOUR not in targets:
        raise ValueError("Cannot establish the boundary to later live monetary rows")
    first_tail = pair(costs[cut])
    if not finite_pair(first_tail) or not same(*first_tail):
        raise ValueError("Invalid live tail monetary state or sum")
    charge = float(targets[cut]["increment"])
    predecessor = (first_tail[0]-charge, first_tail[1]-charge)
    boundary = [pair(costs.get(cut-HOUR))] + known.get(cut-HOUR, [])
    if not any(matches(predecessor, value) for value in boundary):
        raise ValueError("First live-tail charge disagrees with every original repair boundary")
    rows = []
    for stamp, item in sorted(targets.items()):
        if stamp >= cut:
            continue
        old = pair(costs.get(stamp))
        if old != (None, None) and not finite_pair(old):
            raise ValueError(f"Invalid monetary value at UTC {stamp}")
        rows.append({
            "start": stamp, "old_sum": old[0], "old_state": old[1],
            "new_sum": item["new_sum"], "new_state": item["new_state"],
            "source": "repriced",
        })
    delta = round(float(targets[cut]["new_sum"]) - first_tail[0], 9)
    previous = first_tail
    for stamp, row in sorted(costs.items()):
        if stamp < cut:
            continue
        value = pair(row)
        if (not finite_pair(value) or not same(*value)
                or value[0] < previous[0]-EPS or value[1] < previous[1]-EPS):
            raise ValueError(f"Unverified cumulative live-tail change at UTC {stamp}")
        rows.append({
            "start": stamp, "old_sum": value[0], "old_state": value[1],
            "new_sum": round(value[0]+delta, 9),
            "new_state": round(value[1]+delta, 9), "source": "tail",
        })
        previous = value
    if rows[-1]["start"] != checkpoint:
        raise ValueError("Live checkpoint missing from recovery plan")
    # Pin the complete cost snapshot, including absent hours, and tariff
    # evidence. Resume compares all rows to either old or intended values.
    plan = {
        "start": start, "cut": cut, "checkpoint": checkpoint,
        "anchor": list(anchor), "rows": rows,
        "energy_digest": energy_fingerprint(energy_rows, start, cut+HOUR),
        "source_digest": digest(journals),
        "old_writer_sum": writer_sum, "new_writer_sum": rows[-1]["new_sum"],
        "unresolved_hours": sorted(set(unresolved) | {
            int(s) for s in unpriced_hours if int(s) < start or int(s) >= cut
        }),
        "missing_hours": sum(r["old_sum"] is None for r in rows),
        "changed_rows": sum(not matches(
            (r["old_sum"], r["old_state"]), (r["new_sum"], r["new_state"]),
        ) for r in rows),
        "historical_rows": sum(r["source"] == "repriced" for r in rows),
        "tail_rows": sum(r["source"] == "tail" for r in rows),
    }
    plan["digest"] = digest(plan)
    return plan


def verify_snapshot(plan, energy_rows, cost_rows):
    costs = index(cost_rows)
    if not matches(pair(costs.get(plan["start"]-HOUR)), plan["anchor"]):
        raise ValueError("Recovery monetary anchor changed")
    if energy_fingerprint(energy_rows, plan["start"], plan["cut"]+HOUR) != plan["energy_digest"]:
        raise ValueError("Energy changed after the protected recovery preview")
    expected = {int(r["start"]): r for r in plan["rows"]}
    if any(s >= plan["start"] and s not in expected for s in costs):
        raise ValueError("Unexpected cost row appeared outside the recovery plan")
    for stamp, item in expected.items():
        actual = pair(costs.get(stamp))
        if not (matches(actual, (item["old_sum"], item["old_state"]))
                or matches(actual, (item["new_sum"], item["new_state"]))):
            raise ValueError(f"Unexpected monetary value at UTC {stamp}; saved recovery preserved")
    return costs

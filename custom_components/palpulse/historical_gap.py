"""Read-only plans for a single skipped UTC-hour PalPulse energy statistic.

The live importer used to omit an incomplete hour, then resume with the
next verified hour's consumption only. Its raw meter state still advanced.
The *difference* between physical counter movement and recorded sum movement
therefore proves the unaccounted consumption, for exactly one missing hour.

Plans are NOT authority to write. The writer must re-read and compare the
source rows under a lock, create a verified Recorder-inclusive backup,
journal the repair and verify every Recorder operation.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
import math
from typing import Iterable, Mapping

HOUR_SECONDS = 3600
TOLERANCE_KWH = 1e-5
MAX_SINGLE_HOUR_KWH = 100.0


@dataclass(frozen=True)
class GapRepairPlan:
    gap_start: int
    prior_start: int
    following_start: int
    prior_sum: float
    following_sum: float
    following_state: float
    missing_kwh: float
    inferred_gap_state: float
    inferred_gap_sum: float
    adjusted_following_sum: float

    def as_dict(self) -> dict:
        return asdict(self)


def plan_recoverable_gaps(
    raw_rows: Iterable[Mapping[str, object]],
) -> list[GapRepairPlan]:
    """List only isolated gaps proven by matching adjacent raw states and sums.

    Two or more missing hours cannot be assigned by the counter to individual
    clock hours. Discontinuities, already-corrected sums and implausibly large
    differences are intentionally excluded.
    """
    rows = sorted(raw_rows, key=lambda item: int(item["start"]))
    plans = []
    previous = None
    by_stamp = {int(row["start"]): row for row in rows}
    if len(by_stamp) != len(rows):
        return []

    for following in rows:
        if previous is None:
            previous = following
            continue
        prior = previous
        previous = following
        start = int(prior["start"])
        finish = int(following["start"])
        if finish - start != 2 * HOUR_SECONDS:
            continue
        try:
            prior_state = float(prior["state"])
            next_state = float(following["state"])
            prior_sum = float(prior["sum"])
            next_sum = float(following["sum"])
            raw_delta = next_state - prior_state
            imported_next = next_sum - prior_sum
            missing = raw_delta - imported_next
        except (KeyError, TypeError, ValueError, OverflowError):
            continue
        if not all(map(math.isfinite, (
            prior_state, next_state, prior_sum, next_sum,
            raw_delta, imported_next, missing,
        ))):
            continue
        if (
            raw_delta <= 0
            or imported_next < -TOLERANCE_KWH
            or missing <= TOLERANCE_KWH
            or missing > MAX_SINGLE_HOUR_KWH
            or next_state < prior_state
        ):
            continue

        # The adjacent preserved hours must behave as ordinary cumulative
        # meter reads. This avoids crossing a change in calibration or a
        # previously applied Recorder sum correction.
        coherent = True
        for older_start, newer_start in (
            (start - HOUR_SECONDS, start),
            (finish, finish + HOUR_SECONDS),
        ):
            older = by_stamp.get(older_start)
            newer = by_stamp.get(newer_start)
            if older is None or newer is None:
                coherent = False
                break
            try:
                d_state = float(newer["state"]) - float(older["state"])
                d_sum = float(newer["sum"]) - float(older["sum"])
                if not (
                    math.isfinite(d_state) and math.isfinite(d_sum)
                    and d_state >= -TOLERANCE_KWH
                    and d_sum >= -TOLERANCE_KWH
                    and math.isclose(
                        d_state, d_sum, abs_tol=TOLERANCE_KWH, rel_tol=0
                    )
                ):
                    coherent = False
                    break
            except (KeyError, ValueError, TypeError, OverflowError):
                coherent = False
                break
        if not coherent:
            continue

        gap_state = next_state - imported_next
        gap_sum = prior_sum + missing
        if gap_state < prior_state - TOLERANCE_KWH:
            continue
        plans.append(GapRepairPlan(
            gap_start=start + HOUR_SECONDS,
            prior_start=start,
            following_start=finish,
            prior_sum=prior_sum,
            following_sum=next_sum,
            following_state=next_state,
            missing_kwh=round(missing, 9),
            inferred_gap_state=round(gap_state, 9),
            inferred_gap_sum=round(gap_sum, 9),
            adjusted_following_sum=round(next_sum + missing, 9),
        ))
    return plans


def native_hour_pulses(pulses: Mapping[int, int], start: int) -> tuple[int, int] | None:
    """A full original native hour, with a single timestamp phase."""
    samples = sorted((ts, value) for ts, value in pulses.items() if start <= ts < start + HOUR_SECONDS)
    if len(samples) != 60:
        return None
    phase = samples[0][0] % 60
    if any(ts != start + phase + i * 60 or not isinstance(value, int) or not 0 <= value <= 65535
           for i, (ts, value) in enumerate(samples)):
        return None
    return phase, sum(value for _, value in samples)


def plan_with_native_evidence(raw_rows, pulses, calibration, conflicts=(), *, diagnostics=None) -> list[GapRepairPlan]:
    """Prove whole gap blocks, then offer their newest hour first.

    Restoring backwards lets the existing one-hour backup journal shift later
    sums exactly once per hour. A block is eligible only if original native
    pulses agree with both surrounding Recorder counters. A firmware counter
    that itself omitted pulses requires a separate reviewed reconciliation.
    """
    rows = sorted(raw_rows, key=lambda item: int(item["start"]))
    if len({int(row["start"]) for row in rows}) != len(rows):
        if diagnostics is not None:
            diagnostics.append({"reason": "Duplicate Recorder hour rows", "hours": []})
        return []
    conflicts = set(conflicts)
    ordinary = {p.gap_start: p for p in plan_recoverable_gaps(rows)}
    result = []
    for i, (prior, following) in enumerate(zip(rows, rows[1:])):
        start, finish = int(prior["start"]), int(following["start"])
        if finish - start <= HOUR_SECONDS or (finish - start) % HOUR_SECONDS:
            continue
        hours = list(range(start + HOUR_SECONDS, finish, HOUR_SECONDS))
        report = {"hours": hours, "prior_start": start, "following_start": finish,
                  "native_minutes": {str(hour): 0 for hour in hours},
                  "reason": "Not evaluated"}
        if diagnostics is not None:
            diagnostics.append(report)
        for stamp in pulses:
            key = str(stamp // HOUR_SECONDS * HOUR_SECONDS)
            if key in report["native_minutes"]:
                report["native_minutes"][key] += 1
        if any(hour in conflicts for hour in hours):
            report["reason"] = "Conflicting native pulse evidence"
            continue
        values = [native_hour_pulses(pulses, hour) for hour in hours]
        if not all(value is not None for value in values):
            # Legacy isolated-gap inference remains available only where
            # there is no complete native evidence contradicting it.
            if len(hours) == 1 and hours[0] in ordinary:
                result.append(ordinary[hours[0]])
                report["reason"] = "Eligible from isolated Recorder counter evidence"
            else:
                report["reason"] = "Incomplete or invalid original native minute evidence"
            continue
        if calibration is None or not math.isfinite(calibration) or calibration <= 0:
            report["reason"] = "Missing or invalid pulse calibration"
            continue
        if len({value[0] for value in values}) != 1:
            report["reason"] = "Native minute timestamp phases differ"
            continue
        if i == 0 or i + 2 >= len(rows) or int(rows[i - 1]["start"]) != start - HOUR_SECONDS or int(rows[i + 2]["start"]) != finish + HOUR_SECONDS:
            report["reason"] = "Missing adjacent Recorder verification anchors"
            continue
        try:
            prev_state, prev_sum = float(prior["state"]), float(prior["sum"])
            next_state, next_sum = float(following["state"]), float(following["sum"])
            imported_next = next_sum - prev_sum
            amounts = [value[1] / calibration for value in values]
            measurements = {"native_gap_kwh": sum(amounts),
                            "recorder_state_delta_kwh": next_state - prev_state,
                            "recorder_sum_delta_kwh": imported_next,
                            "expected_gap_kwh": next_state - prev_state - imported_next,
                            "difference_kwh": next_state - prev_state - imported_next - sum(amounts)}
            report.update({key: value for key, value in measurements.items() if math.isfinite(value)})
            report["native_hour_kwh"] = {str(hour): amount for hour, amount in zip(hours, amounts) if math.isfinite(amount)}
            # Verify ordinary counter movement on both sides of the block.
            neighbors = [(rows[i - 1], prior), (following, rows[i + 2])]
            if any(not math.isclose(float(b["state"]) - float(a["state"]),
                                   float(b["sum"]) - float(a["sum"]),
                                   abs_tol=TOLERANCE_KWH, rel_tol=0)
                   or float(b["state"]) < float(a["state"]) for a, b in neighbors):
                report["reason"] = "Adjacent Recorder state and sum movements disagree"
                continue
        except (KeyError, TypeError, ValueError, OverflowError):
            report["reason"] = "Invalid Recorder anchor values"
            continue
        if (not all(map(math.isfinite, [prev_state, prev_sum, next_state, next_sum, imported_next, *amounts]))
                or imported_next < 0 or any(not 0 <= amount <= MAX_SINGLE_HOUR_KWH for amount in amounts)
                or not math.isclose(next_state - prev_state, imported_next + sum(amounts),
                                    abs_tol=TOLERANCE_KWH, rel_tol=0)):
            report["reason"] = "Native gap energy does not reconcile with Recorder counters or values are invalid"
            continue
        report["reason"] = "Eligible: complete native evidence and matching Recorder counters"
        amount = amounts[-1]
        result.append(GapRepairPlan(
            gap_start=hours[-1], prior_start=start, following_start=finish,
            prior_sum=prev_sum, following_sum=next_sum, following_state=next_state,
            missing_kwh=amount, inferred_gap_state=next_state - imported_next,
            inferred_gap_sum=prev_sum + amount, adjusted_following_sum=next_sum + amount,
        ))
    return result


def next_native_range(rows, pulses, conflicts, oldest, newest, *, audit_recorded=False):
    """Pick up to six missing UTC hours still inside the meter buffer."""
    stamps = sorted({int(row["start"]) for row in rows})
    if not oldest or not newest or len(stamps) < 2:
        return None
    existing = set(stamps)
    phase = oldest % 60
    candidates = [
        hour for hour in range(stamps[0] + HOUR_SECONDS, stamps[-1], HOUR_SECONDS)
        if hour not in existing and hour not in conflicts
        and hour + phase >= oldest and hour + 3540 + phase <= newest
        and native_hour_pulses(pulses, hour) is None
    ]
    if audit_recorded:
        eligible = {hour for hour in range(stamps[0] + HOUR_SECONDS, stamps[-1] + HOUR_SECONDS, HOUR_SECONDS)
                    if hour not in conflicts and hour + phase >= oldest
                    and hour + 3540 + phase <= newest}
        if candidates:
            last_gap = candidates[-1]
            first = max(last_gap - 3 * HOUR_SECONDS, min(eligible))
            last = min(first + 5 * HOUR_SECONDS, max(eligible))
            if all(hour in eligible for hour in range(first,last+HOUR_SECONDS,HOUR_SECONDS)):
                return first,last+HOUR_SECONDS
        candidates = sorted(hour for hour in eligible if native_hour_pulses(pulses,hour) is None)
    if not candidates:
        return None
    last = first = candidates[-1]
    candidate_set = set(candidates)
    while last - first < 5 * HOUR_SECONDS and first - HOUR_SECONDS in candidate_set:
        first -= HOUR_SECONDS
    return first, last + HOUR_SECONDS

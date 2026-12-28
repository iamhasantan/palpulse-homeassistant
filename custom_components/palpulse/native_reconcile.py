"""Plan measured historical corrections, including total-preserving allocation repairs."""
from __future__ import annotations

import math
from .historical_gap import native_hour_pulses, HOUR_SECONDS as HOUR, TOLERANCE_KWH as TOL

def same(a, b):
    if a is None or b is None:
        return a is None and b is None
    try:
        return math.isclose(float(a), float(b), rel_tol=0, abs_tol=TOL)
    except (ValueError, TypeError, OverflowError):
        return False

def pair(row):
    return None if row is None else [float(row["state"]), float(row["sum"])]

def matches(row, expected):
    try:
        actual = pair(row)
        return actual is None and expected is None or (
            actual is not None and expected is not None
            and all(same(a,b) for a,b in zip(actual, expected, strict=True))
        )
    except (KeyError, ValueError, TypeError, OverflowError):
        return False

def build_native_plan(rows, pulses, calibration, conflicts, last_hour, last_total, *, diagnostics=None):
    """Require complete native spans and two coherent native anchor hours.
    Signed corrections are allowed only for a closed, pulse-conserving block.
    Existing raw states and the live firmware cursor are never modified.
    Missing raw states are reconstructed backwards from the following
    measured anchor; they are not independent historical counter readings.
    """
    if not calibration or not math.isfinite(calibration) or calibration <= 0 or last_hour is None or last_total is None:
        return None
    try:
        ordered = sorted(rows, key=lambda r: int(r["start"]))
        by = {int(r["start"]): r for r in ordered}
        stamps = list(by)
        if len(by) != len(ordered) or not stamps or stamps[-1] != last_hour:
            return None
        if any(t % HOUR for t in stamps) or not same(by[last_hour]["state"], last_total/calibration):
            return None
        if any(not all(math.isfinite(v) for v in pair(r)) for r in ordered):
            return None
        if any(float(b["sum"]) < float(a["sum"])-TOL or float(b["state"]) < float(a["state"])-TOL
               for a,b in zip(ordered,ordered[1:])):
            return None
    except (ValueError, TypeError, KeyError, OverflowError):
        return None
    conflicts = set(conflicts)
    repairs, proven, native = {}, {}, {}
    for t in range(stamps[0]+HOUR, stamps[-1]+1, HOUR):
        value = native_hour_pulses(pulses,t)
        if value is not None and t not in conflicts and 0 <= value[1]/calibration <= 100:
            native[t] = (value[0],value[1]/calibration)
    runs, run = {}, []
    for t in sorted(native):
        if run and (t != run[-1]+HOUR or native[t][0] != native[run[-1]][0]):
            for h in run:
                runs[h] = tuple(run)
            run = []
        run.append(t)
    for h in run:
        runs[h] = tuple(run)
    anchors = set()
    for a,b in zip(stamps,stamps[1:]):
        if b == a+HOUR and b in native:
            sa,sb = pair(by[a]),pair(by[b])
            if same(sb[1]-sa[1],native[b][1]) and same(sb[0]-sa[0],native[b][1]):
                anchors.add(b)
    signed_blocks = []
    blocked = set()
    # Each pair of independently matching anchor hours encloses a finite
    # interval. Only that interval may move recorded pulses between hours.
    # A native timestamp by itself is not an independent wall-clock reference.
    for run in sorted(set(runs.values())):
        matches_in_run = sorted(set(run) & anchors)
        # Check adjacent Recorder intervals for excess measured allocation,
        # including a gap followed by an overcount. Such evidence prohibits
        # additive repairs anywhere in its unclosed discrepancy block.
        over = set()
        for a,b in zip(stamps,stamps[1:]):
            if b in run:
                old = float(by[b]["sum"])-float(by[a]["sum"])
                if old > native[b][1]+TOL:
                    over.add(b)
        for left,right in zip(matches_in_run,matches_in_run[1:]):
            block = list(range(left+HOUR,right,HOUR))
            if not block or not over.intersection(block):
                continue
            blocked.update(block)
            if len(block)>24 or any(h not in by or h not in native for h in block):
                continue
            diffs = []
            valid = True
            for h in block:
                a,b = pair(by[h-HOUR]),pair(by[h])
                old = b[1]-a[1]
                actual = native[h][1]
                # Raw historical states are unchanged; require physical and
                # monetary-independent energy totals to agree at block edges.
                if old < -TOL or old > 100 or not math.isfinite(old):
                    valid = False
                    break
                diffs.append((h,actual,old,actual-old,b[0]))
            lo,hi = pair(by[left]),pair(by[block[-1]])
            total = sum(x[1] for x in diffs)
            if (not valid or not any(x[3]>TOL for x in diffs)
                    or not any(x[3]<-TOL for x in diffs)
                    or not same(hi[0]-lo[0],total)
                    or not same(hi[1]-lo[1],total)
                    or not same(sum(x[3] for x in diffs),0)):
                if diagnostics is not None:
                    diagnostics.append({"hours":block,"reason":"Over-recorded and under-recorded hours do not form a verified total-preserving interval"})
                continue
            signed_blocks.append(block)
            for h,actual,old,delta,state in diffs:
                if not same(delta,0):
                    repairs[h] = {"kwh":actual,"add":delta,"state":state,
                                  "missing":False,"kind":"redistribution",
                                  "old_kwh":old}
            for h in run:
                proven[h] = native[h][1]
            if diagnostics is not None:
                diagnostics.append({"hours":block,"reason":"Eligible: original native minute evidence proves total-preserving hourly redistribution",
                                    "native_hour_kwh":{str(h):actual for h,actual,_,_,_ in diffs},
                                    "recorded_hour_kwh":{str(h):old for h,_,old,_,_ in diffs}})
        # Any excess outside two matching anchors is unresolved. Never add
        # consumption to nearby undercounts while the matching excess is open.
        for h in over:
            if h in blocked:
                continue
            left=max((a for a in matches_in_run if a<h),default=run[0]-HOUR)
            right=min((a for a in matches_in_run if a>h),default=run[-1]+HOUR)
            block=[t for t in run if left<t<right]
            blocked.update(block)
            if diagnostics is not None:
                diagnostics.append({"hours":block,"reason":"Over-recorded hour lacks a closed matching native interval; waiting for evidence"})
    for a,b in zip(stamps,stamps[1:]):
        hours = list(range(a+HOUR,b+1,HOUR))
        if not hours or len(hours)>24 or any(h not in native or h in blocked for h in hours):
            continue
        evidence_run = runs.get(b,())
        if (not all(h in evidence_run for h in hours)
                or not any(h<=a for h in set(evidence_run)&anchors)
                or not any(h>b for h in set(evidence_run)&anchors)):
            # Without following original evidence, an undercount might be
            # compensated by a later overcount not yet retrieved.
            continue
        before,after = pair(by[a]),pair(by[b])
        old = after[1]-before[1]
        amounts = [native[h][1] for h in hours]
        actual = sum(amounts)
        raw = after[0]-before[0]
        if old < -TOL or old > amounts[-1]+TOL or raw < old-TOL or raw > actual+TOL:
            continue
        if same(old,actual) and len(hours)==1:
            continue
        states = [after[0]-sum(amounts[i+1:]) for i in range(len(hours)-1)]
        if states and states[0] < before[0]-TOL:
            continue
        for i,h in enumerate(hours):
            increment = amounts[i] if i<len(states) else amounts[i]-old
            if h not in by or increment > TOL:
                repairs[h] = {"kwh":amounts[i],"add":max(0.0,increment),
                              "state":states[i] if i<len(states) else after[0],
                              "missing":h not in by}
        for h in evidence_run:
            proven[h] = native[h][1]
    if not repairs:
        return None
    first = min(repairs)
    prior = max(t for t in stamps if t<first)
    targets = []
    running = float(by[prior]["sum"])
    shift = 0.0
    for h in sorted(set(t for t in stamps if t>prior)|set(repairs)):
        row = by.get(h)
        item = repairs.get(h)
        if item:
            shift += item["add"]
            if same(shift,0):
                shift = 0.0
        if row is None:
            running += item["kwh"]
            target = [item["state"],running]
        else:
            running = float(row["sum"])+shift
            target = [float(row["state"]),running]
        targets.append({"start":h,"old":pair(row),"new":target})
    if (len(targets)>168 or any(not all(math.isfinite(x) for x in t["new"]) for t in targets)
            or any(b<a-TOL for a,b in zip([float(by[prior]["sum"])]+[t["new"][1] for t in targets[:-1]],
                                          [t["new"][1] for t in targets]))):
        return None
    return {"prior":prior,"anchor":pair(by[prior]),"tail":targets,"calibration":calibration,
            "changes":[{"start":h,**repairs[h]} for h in sorted(repairs)],
            "verified_native":{str(h):v for h,v in proven.items()},
            "added_kwh":sum(x["add"] for x in repairs.values() if x.get("kind")!="redistribution"),
            "redistributed_kwh":sum(x["add"] for x in repairs.values() if x.get("kind")=="redistribution" and x["add"]>0)}

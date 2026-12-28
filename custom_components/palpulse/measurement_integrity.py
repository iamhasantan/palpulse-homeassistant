"""Read-only measurement-quality observations, never authority to repair energy."""
from __future__ import annotations

from datetime import datetime, timedelta
import math
from zoneinfo import ZoneInfo

from .historical_gap import native_hour_pulses
from .overview import _increments, midnight

HOUR = 3600
BLOCK = 300
LOW_WATTS = 30
BASELINE_WATTS = 300
MIN_LOW_BLOCKS = 6
SETTLE = 8100
HISTORY_AGE = 7 * 86400
INCIDENT_AGE = 90 * 86400
MAX_INCIDENTS = 200

def _overlap(a,b):
    return a["start"] < b["end"] and b["start"] < a["end"]

def evidence(pulses, records, conflicts, now):
    """Merge original live pending and historical minutes without guessing."""
    data=dict(pulses)
    bad=set(conflicts)
    for stamp,record in records.items():
        if stamp in data and data[stamp]!=record.pulses:
            bad.add(stamp//HOUR*HOUR)
        else:
            data[stamp]=record.pulses
    return {t:p for t,p in data.items()
            if now-HISTORY_AGE<=t<=now-60 and t//HOUR*HOUR not in bad
            and isinstance(p,int) and 0<=p<=65535}

def low_pulse_intervals(pulses, calibration, now, previous=()):
    """Require full five-minute blocks and a preceding measured load.

    A low interval might be a genuine change in usage or a power outage.
    Only mark it suspicious, even if activity subsequently returns.
    """
    if not calibration or not math.isfinite(calibration) or calibration<=0:
        return []
    groups={}
    for stamp,value in pulses.items():
        groups.setdefault(stamp//BLOCK*BLOCK,[]).append((stamp,value))
    blocks={}
    for start,samples in groups.items():
        samples.sort()
        phase=samples[0][0]%60
        if len(samples)==5 and all(t==start+phase+i*60 for i,(t,_) in enumerate(samples)):
            total=sum(p for _,p in samples)
            blocks[start]=(phase,total,total/calibration*12000,
                           sum(p==0 for _,p in samples))
    runs=[]
    run=[]
    for stamp in sorted(blocks):
        if run and (stamp!=run[-1]+BLOCK or blocks[stamp][0]!=blocks[run[-1]][0] or blocks[stamp][2]>LOW_WATTS):
            runs.append(run)
            run=[]
        if blocks[stamp][2]<=LOW_WATTS:
            run.append(stamp)
    if run:
        runs.append(run)
    out=[]
    for run in runs:
        start,end=run[0],run[-1]+BLOCK
        prior=[blocks.get(start-i*BLOCK) for i in (3,2,1)]
        after=[blocks.get(end+i*BLOCK) for i in (0,1)]
        phase=blocks[start][0]
        prior_valid=all(b is not None and b[0]==phase for b in prior)
        after_valid=all(b is not None and b[0]==phase for b in after)
        baseline=sum(b[2] for b in prior)/3 if prior_valid else None
        returned=after_valid and all(b[2]>LOW_WATTS for b in after) and sum(b[2] for b in after)/2>=BASELINE_WATTS
        old=next((r for r in previous if r["kind"]=="low_pulse" and _overlap(r,{"start":start,"end":end})),None)
        if len(run)<MIN_LOW_BLOCKS and old is None:
            continue
        if old is None and (baseline is None or baseline<BASELINE_WATTS):
            continue
        # Never claim that a gap proves recovery. An older interval without
        # following observations remains unverified, not an active live fault.
        status="activity_returned" if returned else ("ongoing" if now-end<=900 else "return_unverified")
        out.append({"kind":"low_pulse","start":start,"end":end,"status":status,
                    "observed_minutes":len(run)*5,
                    "zero_minutes":sum(blocks[t][3] for t in run),
                    "pulses":sum(blocks[t][1] for t in run),
                    "mean_watts":sum(blocks[t][2] for t in run)/len(run),
                    "baseline_watts":baseline if baseline is not None else (old or {}).get("baseline_watts"),
                    "return_watts":sum(b[2] for b in after)/2 if returned else None})
    return out

def device_sources(prefs, grid):
    """Only compare a sole grid-import meter in an import-only configuration.

    Parent-child relationships and duplicate IDs are excluded. Current Energy
    settings are contextual evidence, not proof of the historical wiring.
    """
    if not isinstance(prefs,dict):
        return [],"Energy dashboard not configured"
    sources=prefs.get("energy_sources") or []
    grids=[s for s in sources if s.get("type")=="grid"]
    if (len(grids)!=1 or any(s.get("type") in ("solar","battery","home") for s in sources)):
        return [],"Requires a single grid import without configured solar, battery or separate home source"
    source=grids[0]
    # Support both the unified and older flow-list preferences.
    if "stat_energy_from" in source:
        imports=[source.get("stat_energy_from")]
        exports=[source.get("stat_energy_to")]
    else:
        imports=[v.get("stat_energy_from") for v in source.get("flow_from",[])]
        exports=[v.get("stat_energy_to") for v in source.get("flow_to",[])]
    if imports!=[grid] or any(exports):
        return [],"PalPulse must be the sole configured grid import; export comparison is not supported"
    devices=prefs.get("device_consumption") or []
    ids={}
    duplicates=set()
    for d in devices:
        sid=d.get("stat_consumption")
        if not isinstance(sid,str) or not sid:
            continue
        if sid in ids:
            duplicates.add(sid)
        ids[sid]=d
    selected=sorted(sid for sid,d in ids.items() if sid not in duplicates
                    and sid!=grid and not sid.startswith("palpulse:")
                    and not d.get("included_in_stat"))
    if len(selected)>100:
        return [],"More than 100 independent device statistics; comparison skipped"
    return selected,("Configured device statistics" if selected else "No eligible top-level device statistics")

def device_intervals(pulses, calibration, now, series):
    """Compare measured native hourly energy with adjacent device sums in kWh."""
    if not calibration or calibration<=0 or not series:
        return []
    increments={sid:_increments(rows) for sid,rows in series.items()}
    result=[]
    for start in sorted({t//HOUR*HOUR for t in pulses}):
        if start+HOUR>now-SETTLE:
            continue
        native=native_hour_pulses(pulses,start)
        if native is None:
            continue
        measured=native[1]/calibration
        values={sid:rows[start] for sid,rows in increments.items()
                if start in rows and 0<=rows[start]<=100}
        total=sum(values.values())
        if not values or total-measured<max(.15,.2*measured):
            continue
        # This is a discrepancy, not evidence sufficient to rewrite a meter.
        result.append({"kind":"device_excess","start":start,"end":start+HOUR,
                       "status":"suspected","hours":[{"start":start,"native_kwh":measured,
                           "device_kwh":total,"difference_kwh":total-measured,
                           "device_count":len(values),"configured_count":len(series),
                           "largest_devices":dict(sorted(values.items(),key=lambda x:-x[1])[:5])}]})
    return result

def merge_incidents(previous, observations, now):
    """Persist stable IDs across replay, restarts, overlapping or extended scans."""
    incidents=[dict(r) for r in previous if r["end"]>=now-INCIDENT_AGE or r.get("status")=="ongoing"]
    for obs in sorted(observations,key=lambda r:r["start"]):
        same=[r for r in incidents if r["kind"]==obs["kind"] and
              (_overlap(r,obs) or (obs["kind"]=="device_excess" and
                 (r["end"]==obs["start"] or obs["end"]==r["start"])))]
        if not same:
            incidents.append({**obs,"id":f"{obs['kind']}_{obs['start']}",
                              "first_seen":now,"notified":False})
            continue
        first=min(same,key=lambda r:r["start"])
        combined={**first,**obs,"start":min([obs["start"]]+[r["start"] for r in same]),
                  "end":max([obs["end"]]+[r["end"] for r in same]),
                  "notified":any(r.get("notified",False) for r in same)}
        if obs["kind"]=="device_excess":
            hours={h["start"]:h for r in same for h in r.get("hours",[])}
            hours.update({h["start"]:h for h in obs["hours"]})
            combined["hours"]=[hours[t] for t in sorted(hours)][-168:]
        else:
            # A truncated replay cannot roll back a previously verified return
            # or replace a more complete historical pulse summary.
            longest=max(same,key=lambda r:r.get("observed_minutes",0))
            if obs["observed_minutes"]<longest.get("observed_minutes",0):
                for key in ("observed_minutes","zero_minutes","pulses","mean_watts","baseline_watts"):
                    combined[key]=longest.get(key)
            if longest.get("status")=="activity_returned" and obs["end"]<=longest["end"]:
                combined["status"]="activity_returned"
                combined["return_watts"]=longest.get("return_watts")
        incidents=[r for r in incidents if r not in same]+[combined]
    for incident in incidents:
        if incident.get("status")=="ongoing" and now-incident["end"]>900:
            incident["status"]="return_unverified"
    return sorted(incidents,key=lambda r:r["start"])[-MAX_INCIDENTS:]

def annotate_overview(overview, incidents):
    """Mark affected recorded totals as suspect; do not alter their values."""
    if not overview:
        return
    zone=ZoneInfo(overview["timezone"])
    end=overview["as_of"]
    day=datetime.fromtimestamp(end,zone).date()
    today=midnight(day,zone)
    month=midnight(day.replace(day=1),zone)
    def affected(start,finish):
        return any(r["start"]<finish and r["end"]>start for r in incidents)
    for prefix,start in (("today",today),("month",month)):
        suspect=affected(start,end)
        for kind in ("energy","cost"):
            overview[f"{prefix}_{kind}"]["suspect"]=suspect
        if prefix=="month" and suspect:
            overview["estimated_month_cost"]=None
            overview["forecast_days"]=None
            overview["forecast_suspect"]=True
    yesterday=midnight(day-timedelta(days=1),zone)
    if affected(today,end) or affected(yesterday,min(today,yesterday+max(0,end-today))):
        overview["energy_change"]=overview["cost_change"]=None
    for row in overview["hourly"]:
        row["suspect"]=affected(row["start"],row["start"]+HOUR)
    for row in overview["daily"]:
        local=datetime.fromtimestamp(row["start"],zone).date()
        row["suspect"]=affected(row["start"],min(end,midnight(local+timedelta(days=1),zone)))

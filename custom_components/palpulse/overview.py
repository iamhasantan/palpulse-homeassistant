"""Read-only overview aggregation from adjacent, real hourly Recorder sums."""
from __future__ import annotations

from calendar import monthrange
from datetime import datetime, time, timedelta, timezone
import math
from zoneinfo import ZoneInfo

from .pricing import free_window_active
from .tariff_history import validate_versions

HOUR = 3600

def midnight(day, zone):
    return int(datetime.combine(day,time.min,tzinfo=zone).timestamp())

def overview_bounds(now, zone_name):
    zone=ZoneInfo(zone_name)
    today=datetime.fromtimestamp(now,zone).date()
    first=min(today.replace(day=1),today-timedelta(days=30),today-timedelta(days=1))
    return midnight(first,zone)//HOUR*HOUR-HOUR, int(now)//HOUR*HOUR

def _number(value):
    if isinstance(value,bool) or not isinstance(value,(int,float)):
        return None
    return float(value) if math.isfinite(value) else None

def _increments(rows):
    index={}
    duplicates=set()
    for row in rows:
        stamp=int(row["start"])
        if stamp in index:
            duplicates.add(stamp)
        index[stamp]=_number(row.get("sum"))
    result={}
    for stamp,value in index.items():
        prior=index.get(stamp-HOUR)
        if stamp in duplicates or stamp-HOUR in duplicates or value is None or prior is None:
            continue
        diff=value-prior
        if diff>=-1e-8:
            result[stamp]=max(0.,diff)
    return result

def _aggregate(values,start,end):
    if end<start or start%HOUR or end%HOUR:
        return {"value":None,"recorded":0,"expected":None,"complete":False}
    stamps=range(start,end,HOUR)
    present=[values[s] for s in stamps if s in values]
    expected=(end-start)//HOUR
    return {"value":sum(present) if present else None,"recorded":len(present),
            "expected":expected,"complete":expected>0 and len(present)==expected}

def _comparison(current,prior):
    if not current["complete"] or not prior["complete"] or current["expected"]!=prior["expected"] or not prior["value"]:
        return None
    return (current["value"]/prior["value"]-1)*100

def build_overview(energy_rows,cost_rows,now,zone_name,versions=(),cost_enabled=False):
    zone=ZoneInfo(zone_name)
    end=int(now)//HOUR*HOUR
    today=datetime.fromtimestamp(now,zone).date()
    start=midnight(today,zone)
    month=midnight(today.replace(day=1),zone)
    previous=midnight(today-timedelta(days=1),zone)
    previous_end=min(previous+max(0,end-start),start)
    energy=_increments(energy_rows)
    cost=_increments(cost_rows) if cost_enabled else {}
    daily_energy=_aggregate(energy,start,end)
    daily_cost=_aggregate(cost,start,end)
    monthly_energy=_aggregate(energy,month,end)
    monthly_cost=_aggregate(cost,month,end)
    # Forecast only from complete local days, rather than demanding an
    # uninterrupted month. A partial day can bias time-of-use and supply
    # charges; never treat missing hours as zero or invent Recorder readings.
    full_days=today.day-1
    samples=[]
    for offset in range(30,0,-1):
        day=today-timedelta(days=offset)
        first=midnight(day,zone)
        last=midnight(day+timedelta(days=1),zone)
        aggregate=_aggregate(cost,first,last)
        if aggregate["complete"]:
            samples.append((first,last,aggregate["value"]))
    month_samples=[s for s in samples if s[0]>=month]
    selected=month_samples if len(month_samples)>=7 else samples
    basis="month" if len(month_samples)>=7 else "recent_30_days"
    forecast=(sum(s[2] for s in selected)/len(selected)*monthrange(today.year,today.month)[1]
              if len(selected)>=7 else None)
    forecast_status=("disabled" if not cost_enabled else "unaligned_boundary"
                     if start%HOUR else "insufficient_days" if forecast is None else "available")
    try:
        tariffs=validate_versions(versions or [])
    except (ValueError,TypeError):
        tariffs=[]
    def free(stamp):
        profile=None
        for version in tariffs:
            local=datetime.fromtimestamp(stamp,ZoneInfo(version["timezone"]))
            if local.date().isoformat()>=version["effective_from"]:
                profile=version
        if profile is None:
            return False
        # Highlight the scheduled free window, not a claim of zero cost.
        tariff_zone=ZoneInfo(profile["timezone"])
        return all(free_window_active(profile["options"],datetime.fromtimestamp(stamp+minute*60,tariff_zone))
                   for minute in range(60))
    hourly=[]
    for stamp in range(end-24*HOUR,end,HOUR):
        local=datetime.fromtimestamp(stamp,zone)
        hourly.append({"start":stamp,"label":local.strftime("%H:%M"),
                       "energy":energy.get(stamp),"cost":cost.get(stamp),
                       "complete":stamp in energy,"free":free(stamp)})
    daily=[]
    for offset in range(29,-1,-1):
        day=today-timedelta(days=offset)
        first=midnight(day,zone)
        last=min(midnight(day+timedelta(days=1),zone),end)
        a=_aggregate(energy,first,last)
        b=_aggregate(cost,first,last)
        daily.append({"start":first,"label":day.strftime("%d %b"),
                      "energy":a["value"],"cost":b["value"],
                      "complete":a["complete"],"recorded":a["recorded"],
                      "expected":a["expected"],"partial_day":day==today})
    return {"timezone":zone_name,"as_of":end,"today_energy":daily_energy,
            "today_cost":daily_cost,"month_energy":monthly_energy,"month_cost":monthly_cost,
            "energy_change":_comparison(daily_energy,_aggregate(energy,previous,previous_end)),
            "cost_change":_comparison(daily_cost,_aggregate(cost,previous,previous_end)),
            "estimated_month_cost":forecast,
            "forecast_days":len(selected) if forecast is not None else None,
            "forecast_days_available":len(samples),
            "forecast_month_days":len(month_samples),
            "forecast_month_elapsed_days":full_days,
            "forecast_basis":basis if forecast is not None else None,
            "forecast_partial":forecast is not None and (basis!="month" or len(month_samples)<full_days),
            "forecast_status":forecast_status,
            "forecast_sample_intervals":[[s[0],s[1]] for s in selected] if forecast is not None else [],
            "cost_enabled":cost_enabled,"hourly":hourly,"daily":daily}

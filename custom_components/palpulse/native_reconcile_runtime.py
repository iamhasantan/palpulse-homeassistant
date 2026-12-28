"""Backup-first automatic repair of fully evidenced missing/undercounted hours."""
from __future__ import annotations

import asyncio
from contextlib import AsyncExitStack
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
import logging
import time

from homeassistant.helpers.storage import Store
from .const import DOMAIN
from .gap_repair_runtime import _read_energy
from .native_reconcile import build_native_plan, matches, same
from .historical_gap import native_hour_pulses
from .recovery_activity import (activity, candidate_key, collection_ready, fingerprint,
                                record_failure, retry_allowed, clear_failure, repair_hours)

_LOGGER = logging.getLogger(__name__)
INCOMPLETE = ("prepared","writing","verified")

def pending(importer):
    return bool(getattr(importer,"_native_repair",{}).get("status") in INCOMPLETE)

def _entry(importer):
    hass = importer.hass
    entry_id = next((k for k,v in hass.data.get(DOMAIN,{}).items() if v is importer),None)
    return hass.config_entries.async_get_entry(entry_id) if entry_id else None

async def _other_work(hass, entry, importer, *, cost_digest=None):
    data = hass.data
    for key in ("migration","cost_migration"):
        manager = data.get(f"{DOMAIN}_{key}",{}).get(entry.entry_id)
        if manager and (manager.busy or getattr(manager,"journal",{}).get("status") in ("prepared","applying","failed","undoing")):
            return True
    if data.get(f"{DOMAIN}_cost_reconcile_active",{}).get(entry.entry_id):
        return True
    from .unified_cost_recovery import active_recovery
    if await active_recovery(hass,importer.mac):
        return True
    for key in ("hour_gap_repair","missing_cost_repair","cost_reconcile"):
        saved = await Store(hass,1,f"{DOMAIN}_{key}_{importer.mac}").async_load() or {}
        if saved.get("status") in (*INCOMPLETE,"adjusted"):
            if key=="cost_reconcile" and cost_digest and saved.get("digest")==cost_digest:
                continue
            return True
    return False

async def _save(importer):
    await importer._store.async_save(importer._snapshot())
    importer._notify_health()

async def _read_index(importer, start=None):
    rows = await _read_energy(importer.hass,importer.statistic_id,start=start)
    index = {int(r["start"]):r for r in rows}
    if len(index)!=len(rows):
        raise ValueError("Duplicate Recorder rows; automatic native repair stopped")
    return rows,index

async def _verify_and_write(importer, saved):
    plan = saved["plan"]
    _,index = await _read_index(importer,plan["prior"])
    if not same(plan["calibration"],importer._calibration):
        raise ValueError("Calibration changed after native repair was prepared")
    if any(int(h) in importer._historical_conflicts for h in plan["verified_native"]):
        raise ValueError("Native evidence conflicted after the repair was prepared")
    if not matches(index.get(plan["prior"]),plan["anchor"]):
        raise ValueError("Original Recorder repair anchor changed")
    tail = plan["tail"]
    expected_stamps = {r["start"] for r in tail}
    if importer._last_hour!=tail[-1]["start"] or any(t>plan["prior"] and t not in expected_stamps for t in index):
        raise ValueError("Recorder tail changed outside native repair journal")
    if importer._accounted_pulses is None or not importer._calibration or not same(tail[-1]["new"][0], importer._last_total/importer._calibration):
        raise ValueError("Live raw meter cursor does not match repair plan")
    for r in tail:
        actual=index.get(r["start"])
        if not (matches(actual,r["old"]) or matches(actual,r["new"])):
            raise ValueError(f"Unexpected Recorder energy at UTC {r['start']}; keep backup and journal")
    saved["status"]="writing"
    await _save(importer)
    for offset in range(0,len(tail),12):
        chunk=tail[offset:offset+12]
        writes=[{"start":datetime.fromtimestamp(r["start"],timezone.utc),"state":r["new"][0],"sum":r["new"][1]}
                for r in chunk if not matches(index.get(r["start"]),r["new"])]
        if writes:
            await importer._import(writes)
        for delay in (0,.1,.25,.5,1,2,4,5,5):
            if delay:
                await asyncio.sleep(delay)
            _,checked=await _read_index(importer,plan["prior"])
            if all(matches(checked.get(r["start"]),r["new"]) for r in chunk):
                break
            if any(not (matches(checked.get(r["start"]),r["old"]) or matches(checked.get(r["start"]),r["new"])) for r in chunk):
                raise ValueError("Unexpected Recorder values during native repair")
        else:
            raise ValueError("Recorder has not confirmed native repair batch; resume protected journal")
        saved["rows_verified"]=offset+len(chunk)
        await _save(importer)
    _,final=await _read_index(importer,plan["prior"])
    if not all(matches(final.get(r["start"]),r["new"]) for r in tail):
        raise ValueError("Native repair final verification failed")
    importer._sum_offset=tail[-1]["new"][1]-importer._accounted_pulses/importer._calibration
    for item in plan["changes"]:
        if item["missing"] and item["start"] not in importer._repaired_gap_hours:
            importer._repaired_gap_hours.add(item["start"])
            importer._gap_count=max(0,importer._gap_count-1)
    zone=ZoneInfo(importer.hass.config.time_zone)
    days={datetime.fromtimestamp(r["start"],timezone.utc).astimezone(zone).date().isoformat() for r in plan["changes"]}
    saved["cost_days"]=sorted(set(saved.get("cost_days",[]))|days)
    saved["cost_native"]={**saved.get("cost_native",{}),**plan["verified_native"]}
    saved["status"]="complete"
    saved["completed_at"]=int(time.time())
    saved["cost_status"]="Pending dated tariff verification"
    importer._status_message=f"Automatically reconciled {len(plan['changes'])} native energy hours"
    try:
        await _save(importer)
    except BaseException:
        # A failed/cancelled durable completion must not release live writes.
        saved["status"]="writing"
        raise
    _LOGGER.info("PalPulse native energy repair verified: %.9f kWh; backup %s",plan["added_kwh"],saved["backup_id"])

async def _save_cost(importer):
    async with importer._lock:
        await _save(importer)

async def _cost(importer,entry,saved):
    """Reprice only with complete evidence and unchanged unrelated charges."""
    from .cost_reconcile_runtime import preview_cost_reconciliation, apply_cost_reconciliation
    from .pricing import CONF_PRICING_MODE, MODE_HOME_ASSISTANT
    hass=importer.hass
    days=saved.get("cost_days",[])
    if not days:
        return
    writer=hass.data.get(f"{DOMAIN}_cost",{}).get(entry.entry_id)
    if entry.options.get(CONF_PRICING_MODE,MODE_HOME_ASSISTANT)==MODE_HOME_ASSISTANT:
        saved["cost_status"]="PalPulse custom pricing not enabled"
        saved["cost_days"]=[]
        await _save_cost(importer)
        return
    if writer is None:
        raise ValueError("Custom cost recorder not ready")
    digest=saved.get("cost_digest")
    journal=await Store(hass,1,f"{DOMAIN}_cost_reconcile_{importer.mac}").async_load() or {}
    if digest and journal.get("digest")==digest and journal.get("status")=="complete":
        saved["cost_status"]="Cost reconciliation verified"
        saved["cost_days"]=[]
        await _save_cost(importer)
        return
    if await _other_work(hass,entry,importer,cost_digest=digest):
        raise ValueError("Another protected historical repair needs review")
    if digest and journal.get("digest")==digest and journal.get("status") in INCOMPLETE:
        result=await apply_cost_reconciliation(hass,entry,journal["start_date"],journal["end_date"],digest, automatic_native=True)
    else:
        zone=ZoneInfo(hass.config.time_zone)
        end_day=datetime.now(zone).date().isoformat()
        end_utc=(importer._last_hour+3600) if importer._last_hour is not None else None
        plan=await preview_cost_reconciliation(hass,entry,min(days),end_day,end_utc=end_utc)
        items=plan["rows"]
        if (not plan["repair_safe"] or plan["missing_energy_hours"] or plan["retained_hours"]
                or plan["free_uncertain_dates"] or not items
                or len(items)!=(plan["end_utc"]-plan["start_utc"])//3600
                or plan["anchor_utc"]!=plan["start_utc"]-3600):
            raise ValueError("Cost reconciliation requires complete dated tariff and energy evidence")
        original=plan["anchor_sum"]
        native=saved.get("cost_native",saved["plan"]["verified_native"])
        corrected={int(h["start"]) for h in saved["plan"]["changes"]}
        for r in items:
            if r["source"]!="verified" or r["start"] in corrected:
                if r["start"] in importer._historical_conflicts:
                    raise ValueError("Conflicting native evidence prevents automatic cost correction")
                amount=native.get(str(r["start"]))
                if amount is None:
                    raw=native_hour_pulses(importer._historical_pulses,r["start"])
                    if raw and r["start"] not in importer._historical_conflicts:
                        amount=raw[1]/importer._calibration
                if r["source"] not in ("recorded_sum","verified") or not same(amount,r["kwh"]):
                    raise ValueError("An hour lacks independently verified native energy for cost repair")
            old=r.get("old_sum")
            if r["date"] not in days and (old is None or original is None or not same(old-original,r["increment"])):
                raise ValueError("Unrelated billing day has a different charge; review before automatic repricing")
            original=old
        saved["cost_digest"]=plan["digest"]
        saved["cost_status"]="Applying verified dated tariff plan"
        await _save_cost(importer)
        result=await apply_cost_reconciliation(hass,entry,min(days),end_day,plan["digest"], automatic_native=True, automatic_end_utc=plan["end_utc"])
    saved["cost_status"]="Cost reconciliation verified" if result.get("applied") else "Costs already match"
    saved["cost_result"]={k:result.get(k) for k in ("applied","changed_hours","backup_id","net_cost_change")}
    saved["cost_days"]=[]
    await _save_cost(importer)

def _cost_evidence_key(importer,saved):
    zone=ZoneInfo(importer.hass.config.time_zone)
    dates=set(saved.get("cost_days",[]))
    return fingerprint(sorted((t,p) for t,p in importer._historical_pulses.items()
                       if datetime.fromtimestamp(t,timezone.utc).astimezone(zone).date().isoformat() in dates))

async def _cost_attempt(importer, entry, saved, control, now):
    if not saved.get("cost_days"):
        return
    from .panel_settings import pricing_revision
    journal=await Store(importer.hass,1,f"{DOMAIN}_cost_reconcile_{importer.mac}").async_load() or {}
    # A later live hour is not by itself a new reason to create a backup.
    # New native evidence, tariff changes or committed journal progress are.
    key=fingerprint([saved.get("cost_days"),saved.get("cost_native"),
                     pricing_revision(entry.options,importer.hass.config.time_zone),
                     journal.get("status"),journal.get("rows_committed",0),
                     sorted(importer._historical_conflicts),
                     _cost_evidence_key(importer,saved)])
    if not retry_allowed(control,"cost",key,now):
        return
    activity(control,"cost",key,now,status="attempting",
             dates=list(saved["cost_days"]),reason="Reprice independently verified energy corrections")
    await _save_cost(importer)
    try:
        await _cost(importer,entry,saved)
    except Exception as err:
        saved["cost_status"]=f"Cost correction deferred: {err}"[:300]
        # A newly prepared journal is part of the same failed attempt; use
        # its persisted progress for the next retry key.
        journal=await Store(importer.hass,1,f"{DOMAIN}_cost_reconcile_{importer.mac}").async_load() or {}
        retry_key=fingerprint([saved.get("cost_days"),saved.get("cost_native"),
                     pricing_revision(entry.options,importer.hass.config.time_zone),
                     journal.get("status"),journal.get("rows_committed",0),
                     sorted(importer._historical_conflicts),
                     _cost_evidence_key(importer,saved)])
        record_failure(control,"cost",retry_key,now,err)
        activity(control,"cost",key,now,status="deferred",reason=str(err)[:300])
    else:
        clear_failure(control,"cost")
        activity(control,"cost",key,now,status="complete",reason=saved.get("cost_status"),
                 **saved.get("cost_result",{}))
    await _save_cost(importer)

async def reconcile(importer):
    """Group new corrections; resume protected journals without another backup."""
    if importer._halted or importer._accounted_pulses is None or not hasattr(importer.hass,"config_entries"):
        return
    if getattr(importer,"_native_reconcile_running",False):
        return
    monotonic=time.monotonic()
    if monotonic < getattr(importer,"_native_reconcile_after",0):
        return
    importer._native_reconcile_running=True
    importer._native_reconcile_after=monotonic+900
    now=int(time.time())
    control=importer._native_recovery_control
    key=None
    try:
        hass=importer.hass
        entry=_entry(importer)
        if entry is None:
            return
        saved=importer._native_repair
        # A partially written cost journal must finish before another energy
        # repair may change its source. Do not start new pricing while native
        # evidence is still being consolidated.
        journal=await Store(hass,1,f"{DOMAIN}_cost_reconcile_{importer.mac}").async_load() or {}
        if (saved.get("status")=="complete" and saved.get("cost_days")
                and journal.get("status") in INCOMPLETE
                and journal.get("digest")==saved.get("cost_digest")):
            await _cost_attempt(importer,entry,saved,control,now)
            return
        if await _other_work(hass,entry,importer):
            return
        manager=hass.data.get(f"{DOMAIN}_migration",{}).get(entry.entry_id)
        writer=hass.data.get(f"{DOMAIN}_cost",{}).get(entry.entry_id)
        resuming=pending(importer)
        if resuming:
            plan=saved["plan"]
            key=candidate_key(plan)
        else:
            rows,_=await _read_index(importer)
            plan=build_native_plan(rows,importer._historical_pulses,importer._calibration,
                                   importer._historical_conflicts,importer._last_hour,importer._last_total)
            if not plan:
                if control.pop("candidate",None) is not None:
                    await _save_cost(importer)
                if saved.get("status")=="complete":
                    await _cost_attempt(importer,entry,saved,control,now)
                return
            key=candidate_key(plan)
            if not collection_ready(control,key,now):
                activity(control,"energy",key,now,status="collecting",hours=repair_hours(plan),
                         added_kwh=plan["added_kwh"],redistributed_kwh=plan.get("redistributed_kwh",0),
                         reason="Grouping historical evidence before backup and repair")
                await _save_cost(importer)
                return
        if manager is None or not retry_allowed(control,"energy",key,now):
            return
        # Freeze the selected live tail before creating the backup. Incoming
        # events wait behind the same importer/writer locks used for repair.
        # A normal next hour cannot invalidate the plan during backup creation.
        async with AsyncExitStack() as locks:
            await locks.enter_async_context(importer._lock)
            if writer:
                await locks.enter_async_context(writer._lock)
            if await _other_work(hass,entry,importer):
                return
            if resuming:
                await manager._verify_prior_backup(saved["backup_id"])
            else:
                rows,_=await _read_index(importer)
                fresh=build_native_plan(rows,importer._historical_pulses,importer._calibration,
                                         importer._historical_conflicts,importer._last_hour,importer._last_total)
                if not fresh or candidate_key(fresh)!=key:
                    return
                plan=fresh
                activity(control,"energy",key,now,status="attempting",hours=repair_hours(plan),
                         added_kwh=plan["added_kwh"],redistributed_kwh=plan.get("redistributed_kwh",0),
                         reason="Complete original native minutes differ from Recorder increments")
                await _save(importer)
                backup_id=await manager._backup("before automatic native energy reconciliation")
                await manager._verify_prior_backup(backup_id)
                rows,_=await _read_index(importer)
                if build_native_plan(rows,importer._historical_pulses,importer._calibration,
                                     importer._historical_conflicts,importer._last_hour,importer._last_total)!=plan:
                    raise ValueError("Recorder changed outside repair locks during backup; no writes")
                if saved:
                    await Store(hass,1,f"{DOMAIN}_native_archive_{importer.mac}_{saved.get('completed_at',0)}").async_save(saved)
                pending_days=list(saved.get("cost_days",[]))
                cost_native=dict(saved.get("cost_native",{})) if pending_days else {}
                saved={"status":"prepared","backup_id":backup_id,"plan":plan,"rows_verified":0,
                       "cost_days":pending_days,"cost_native":cost_native}
                importer._native_repair=saved
                await _save(importer)
            await _verify_and_write(importer,saved)
            clear_failure(control,"energy")
            control.pop("candidate",None)
            activity(control,"energy",key,now,status="complete",hours=repair_hours(plan),
                     added_kwh=plan["added_kwh"],redistributed_kwh=plan.get("redistributed_kwh",0),backup_id=saved["backup_id"],
                     reason="Original native hourly allocation reconciled and Recorder rows verified")
            await _save(importer)
        await _cost_attempt(importer,entry,saved,control,now)
        importer._native_repair_error=None
    except Exception as err:
        importer._native_repair_error=f"{type(err).__name__}: {err}"[:300]
        if key is not None:
            record_failure(control,"energy",key,now,err)
            activity(control,"energy",key,now,status="deferred",reason=str(err)[:300])
            await _save_cost(importer)
        importer._notify_health()
        _LOGGER.warning("PalPulse automatic native reconciliation deferred: %s",err)
    finally:
        importer._native_reconcile_running=False

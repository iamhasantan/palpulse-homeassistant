"""Periodic read-only audit and deduplicated persistent notifications."""
from __future__ import annotations

from datetime import datetime, timezone
import logging
import time

from .const import DOMAIN
from .pulse_diagnostics import remember_checkpoint, correlate, capture_incidents
from .measurement_integrity import (evidence, low_pulse_intervals, device_sources,
                                     device_intervals, merge_incidents, HISTORY_AGE, HOUR)

_LOGGER=logging.getLogger(__name__)

async def _device_series(importer, now):
    """Use HA Energy preferences and Recorder read APIs, not guessed entities."""
    try:
        from homeassistant.components.energy.data import async_get_manager
        from homeassistant.components.recorder.statistics import get_metadata, statistics_during_period
        from homeassistant.helpers.recorder import get_instance
    except ImportError:
        return {},"Energy dashboard comparison unavailable"
    manager=await async_get_manager(importer.hass)
    ids,reason=device_sources(manager.data,importer.statistic_id)
    if not ids:
        return {},reason
    start=(now-HISTORY_AGE)//HOUR*HOUR-HOUR
    end=now//HOUR*HOUR
    def read():
        meta=get_metadata(importer.hass,statistic_ids=set(ids))
        eligible={sid for sid in ids if sid in meta
                  and meta[sid][1].get("has_sum")
                  and meta[sid][1].get("unit_of_measurement") in ("Wh","kWh","MWh")
                  and (meta[sid][1].get("unit_class")=="energy"
                       or meta[sid][1].get("unit_of_measurement")=="kWh")}
        if not eligible:
            return {},0
        rows=statistics_during_period(importer.hass,datetime.fromtimestamp(start,timezone.utc),
                                      datetime.fromtimestamp(end,timezone.utc),eligible,
                                      "hour",{"energy":"kWh"},{"sum"})
        return {sid:rows.get(sid,[]) for sid in eligible},len(eligible)
    series,count=await get_instance(importer.hass).async_add_executor_job(read)
    return series,f"Comparing {count}/{len(ids)} eligible top-level device statistics (current Energy configuration)"

async def _notify(importer, pending):
    services=getattr(importer.hass,"services",None)
    if services is None or not services.has_service("persistent_notification","create"):
        return False
    lines=[]
    for r in pending[-10:]:
        start=datetime.fromtimestamp(r["start"],timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        finish=datetime.fromtimestamp(r["end"],timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        label="Possible pulse detection interruption" if r["kind"]=="low_pulse" else "Device energy exceeds native grid measurement"
        lines.append(f"- {label}: {start} to {finish}")
    await services.async_call("persistent_notification","create",{
        "notification_id":f"palpulse_measurement_integrity_{importer.mac}",
        "title":"PalPulse: measurement integrity warning",
        "message":"\n".join(lines)+"\n\nCheck the optical sensor attachment, meter LED, power outages and Energy device configuration. These are suspected measurement issues, not proven missing kWh. Recorded energy and costs have not been changed. See PalPulse > Recovery.",
    },blocking=True)
    return True

async def scan(importer):
    """Run independently of repair, at most every five minutes per meter."""
    if importer._measurement_scan_running:
        return
    importer._measurement_scan_running=True
    try:
        now=int(time.time())
        async with importer._lock:
            calibration=importer._calibration
            data=evidence(importer._historical_pulses,importer._records,
                          importer._historical_conflicts,now)
            previous=list(importer._measurement_integrity.get("incidents",[]))
        if not calibration or not data:
            return
        observations=low_pulse_intervals(data,calibration,now,previous)
        # Device comparison is slower and only needs a fifteen-minute cadence.
        if now-importer._measurement_device_checked>=900:
            importer._measurement_device_checked=now
            try:
                series,status=await _device_series(importer,now)
                observations.extend(device_intervals(data,calibration,now,series))
            except Exception as err:
                status=f"Device comparison unavailable: {type(err).__name__}"
                _LOGGER.debug("PalPulse optional device comparison unavailable: %s",err)
        else:
            status=importer._measurement_integrity.get("device_check","Waiting for device comparison")
        async with importer._lock:
            # If conflicting evidence arrived during the read, do not publish
            # a newly inferred incident from it. Existing warnings are retained.
            if calibration!=importer._calibration:
                return
            conflicts=importer._historical_conflicts
            observations=[r for r in observations if not any(
                h<r["end"] and h+HOUR>r["start"] for h in conflicts)]
            incidents=merge_incidents(previous,observations,now)
            hass_data=getattr(importer.hass,"data",{})
            entry_id=next((k for k,v in hass_data.get(DOMAIN,{}).items() if v is importer),None)
            checkpoint=hass_data.get(f"{DOMAIN}_checkpoint",{}).get(entry_id)
            samples=remember_checkpoint(importer._measurement_integrity.get("checkpoint_samples",[]),checkpoint,now)
            checks={k:v for k,v in importer._measurement_integrity.get("rechecks",{}).items()
                    if int(k)+HOUR>=now-HISTORY_AGE}
            for incident in incidents:
                if incident["kind"]=="low_pulse":
                    context=correlate(samples,incident["start"],incident["end"])
                    if context is not None:
                        incident["ble_context"]=context
                    incident["rechecks"]=[{"hour":int(k),"status":v["status"],
                                           "minutes":len(v["received"])}
                                          for k,v in sorted(checks.items())
                                          if int(k)<incident["end"] and int(k)+HOUR>incident["start"]]
            captures=capture_incidents(importer._measurement_integrity.get("incident_captures",{}),
                                       incidents,data,samples,now)
            state={"incident_captures":captures,"incidents":incidents,"last_checked":now,
                   "native_minutes":len(data),"device_check":status,
                   "checkpoint_samples":samples,"rechecks":checks}
            importer._measurement_integrity=state
            await importer._store.async_save(importer._snapshot())
            importer._notify_health()
        pending=[r for r in incidents if not r.get("notified") and r["end"]>=now-HISTORY_AGE]
        if pending and await _notify(importer,pending):
            async with importer._lock:
                sent={r["id"] for r in pending}
                for r in importer._measurement_integrity["incidents"]:
                    if r["id"] in sent:
                        r["notified"]=True
                await importer._store.async_save(importer._snapshot())
    except Exception:
        # A diagnostic or notification failure must never stop metering/repair.
        _LOGGER.exception("PalPulse measurement integrity scan failed")
    finally:
        importer._measurement_scan_running=False

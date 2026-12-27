"""Admin-confirmed, backup-first recovery of two interrupted cost journals."""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone
import time

from homeassistant.components.recorder.models import StatisticMeanType
from homeassistant.components.recorder.statistics import async_add_external_statistics
from homeassistant.helpers.recorder import get_instance
from homeassistant.helpers.storage import Store

from .const import DOMAIN
from .cost_reconcile_plan import HOUR
from .cost_reconcile_runtime import _read
from .panel_settings import pricing_revision
from .tariff_history import CONF_TARIFF_VERSIONS, captured_tariff, validate_versions
from .unified_cost_plan import (
    INCOMPLETE, digest, make_plan, matches, pair, same, scope, verify_snapshot,
)

KINDS = ("cost_reconcile", "missing_cost_repair")
_LOGGER = logging.getLogger(__name__)
# Recorder imports are queued. A queue barrier can return before a dequeued
# import has committed (or before a requeued import runs). Read back exact
# values with a bounded wait, rather than re-submit or assume success.
VERIFY_DELAYS = (0, .1, .25, .5, 1, 2, 4) + (5,) * 10


async def verify_batch(hass, statistic_id, chunk, offset):
    """Wait for the queued upsert to become observable, without writing again."""
    pending = []
    for delay in VERIFY_DELAYS:
        if delay:
            await asyncio.sleep(delay)
        confirmed = await _read(
            hass, (statistic_id,), chunk[0]["start"], chunk[-1]["start"]+HOUR,
        )
        by_hour = {int(r["start"]): r for r in confirmed.get(statistic_id, [])}
        pending = []
        for item in chunk:
            stamp = item["start"]
            actual = pair(by_hour.get(stamp))
            target = (item["new_sum"], item["new_state"])
            if matches(actual, target):
                continue
            original = (item["old_sum"], item["old_state"])
            if not matches(actual, original):
                raise ValueError(
                    f"Unexpected Recorder value during recovery batch {offset//12+1}, "
                    f"UTC {stamp}: actual={actual}, original={original}, target={target}. "
                    "Journal retained; no further batch submitted"
                )
            pending.append((stamp, actual, target))
        if not pending:
            return
    stamp, actual, target = pending[0]
    raise ValueError(
        f"Recorder verification timed out for recovery batch {offset//12+1}; "
        f"{len(pending)} row(s) still original, first UTC {stamp}: "
        f"actual={actual}, target={target}. Journal retained; no further batch submitted"
    )


def store(hass, mac, kind="unified_cost_recovery"):
    return Store(hass, 1, f"{DOMAIN}_{kind}_{mac}")


async def active_recovery(hass, mac):
    saved = await store(hass, mac).async_load() or {}
    return saved.get("status") in INCOMPLETE


async def originals(hass, mac):
    return {kind: await store(hass, mac, kind).async_load() or {} for kind in KINDS}


def is_overlapping(journals):
    return all(j.get("status") in INCOMPLETE and j.get("plan", {}).get("rows")
               for j in journals.values())


def context(hass, entry):
    key = entry.entry_id
    importer = hass.data.get(DOMAIN, {}).get(key)
    writer = hass.data.get(f"{DOMAIN}_cost", {}).get(key)
    manager = hass.data.get(f"{DOMAIN}_migration", {}).get(key)
    cm = hass.data.get(f"{DOMAIN}_cost_migration", {}).get(key)
    if importer is None or writer is None or manager is None:
        raise ValueError("Meter, cost writer or backup manager unavailable")
    if manager.busy or (cm is not None and cm.busy):
        raise ValueError("Finish the existing migration before protected recovery")
    return importer, writer, manager


def price_revision(hass, entry):
    versions = validate_versions(entry.options.get(CONF_TARIFF_VERSIONS, []))
    if not versions or versions[-1]["options"] != captured_tariff(entry.options):
        raise ValueError("Save the actual dated tariff settings before recovery")
    return pricing_revision(entry.options, hass.config.time_zone)


async def read_inputs(hass, importer, writer, start, end):
    await get_instance(hass).async_block_till_done()
    result = await _read(
        hass, (importer.statistic_id, writer.statistic_id), start-HOUR,
        max(end+HOUR, int(time.time())//HOUR*HOUR+HOUR),
    )
    return result.get(importer.statistic_id, []), result.get(writer.statistic_id, [])


async def assess_locked(hass, entry, importer, writer):
    journals = await originals(hass, importer.mac)
    first, _, checkpoint = scope(journals, hass.config.time_zone, writer._last_hour)
    if writer._pending or getattr(writer, "_recorder_conflict", None):
        raise ValueError("Resolve pending or conflicting live monetary jobs first")
    rev = price_revision(hass, entry)
    energy, costs = await read_inputs(hass, importer, writer, first, checkpoint)
    plan = make_plan(
        journals, energy, costs, entry.options.get(CONF_TARIFF_VERSIONS, []),
        hass.config.time_zone, checkpoint, writer._sum, writer._unpriced_hours,
    )
    plan["pricing_revision"] = rev
    plan["digest"] = digest({k: v for k, v in plan.items() if k != "digest"})
    return plan, journals


def report(plan, resume=False):
    return {
        "unified": True, "status": "resume_required" if resume else "ready",
        "digest": plan["digest"], "missing_hours": plan["missing_hours"],
        "historical_rows": plan["historical_rows"], "tail_rows": plan["tail_rows"],
        "changed_rows": plan["changed_rows"], "unresolved_hours": len(plan["unresolved_hours"]),
        "old_total": plan["old_writer_sum"], "new_total": plan["new_writer_sum"],
        "reason": (
            "Resume the saved protected recovery; live monetary writes are paused."
            if resume else
            "Both stopped journals checked against Recorder. Reprice affected "
            "billing days and preserve later recorded charges. A fresh verified "
            "backup protects the current state, not the missing pre-repair state."
        ),
    }


async def _check_sources(hass, mac, saved):
    current = await originals(hass, mac)
    for kind, original in saved["originals"].items():
        expected = dict(original)
        superseded = {**expected, "status": "superseded",
                      "superseded_by": "unified_cost_recovery",
                      "superseded_backup": saved["backup_id"],
                      "superseded_digest": saved["plan"]["digest"]}
        if current[kind] not in (expected, superseded):
            raise ValueError("Original repair journal changed; protected recovery retained")


async def check_resume(hass, entry, importer, writer, saved):
    plan = saved["plan"]
    if price_revision(hass, entry) != plan["pricing_revision"]:
        raise ValueError("Historical pricing changed during protected recovery")
    if digest({k: v for k, v in plan.items() if k != "digest"}) != plan["digest"]:
        raise ValueError("Saved protected recovery digest does not match")
    if (writer._last_hour != plan["checkpoint"]
            or not any(same(writer._sum, v) for v in (
                plan["old_writer_sum"], plan["new_writer_sum"],
            ))):
        raise ValueError("Live cost checkpoint changed during protected recovery")
    if any(int(job["start"]) <= plan["checkpoint"] for job in writer._pending):
        raise ValueError("A pending job overlaps protected recovery")
    await _check_sources(hass, importer.mac, saved)
    energy, costs = await read_inputs(
        hass, importer, writer, plan["start"], plan["checkpoint"],
    )
    return verify_snapshot(plan, energy, costs)


async def preview(hass, entry):
    importer, writer, manager = context(hass, entry)
    async with importer._lock:
        async with writer._lock:
            saved = await store(hass, importer.mac).async_load() or {}
            if saved.get("status") in INCOMPLETE:
                await manager._verify_prior_backup(saved["backup_id"])
                await check_resume(hass, entry, importer, writer, saved)
                result = report(saved["plan"], resume=True)
                result["rows_committed"] = int(saved.get("rows_committed", 0))
                result["planned_rows"] = len(saved["plan"]["rows"])
                if saved.get("last_error"):
                    result["reason"] += " Last stop: " + saved["last_error"]
                return result
            plan, _ = await assess_locked(hass, entry, importer, writer)
            return report(plan)


async def apply(hass, entry, *, confirm, expected_digest):
    if not confirm or not isinstance(expected_digest, str) or len(expected_digest) != 64:
        raise ValueError("Assess and explicitly confirm the protected recovery digest first")
    importer, writer, manager = context(hass, entry)
    if getattr(importer, "_native_repair", {}).get("status") in ("prepared", "writing", "verified"):
        raise ValueError("Finish protected native energy reconciliation first")
    key = entry.entry_id
    active = hass.data.setdefault(f"{DOMAIN}_cost_reconcile_active", {})
    if active.get(key):
        raise ValueError("Another cost correction is active")
    active[key] = True
    journal_store = store(hass, importer.mac)
    try:
        async with importer._lock:
            async with writer._lock:
                context(hass, entry)
                if getattr(importer, "_native_repair", {}).get("status") in ("prepared", "writing", "verified"):
                    raise ValueError("Finish protected native energy reconciliation first")
                saved = await journal_store.async_load() or {}
                if saved.get("status") in INCOMPLETE:
                    if saved["plan"]["digest"] != expected_digest:
                        raise ValueError("Review the saved recovery again")
                    await manager._verify_prior_backup(saved["backup_id"])
                    current = await check_resume(hass, entry, importer, writer, saved)
                else:
                    plan, old_journals = await assess_locked(hass, entry, importer, writer)
                    if plan["digest"] != expected_digest:
                        raise ValueError("Recorder or tariffs changed since assessment; assess again")
                    backup_id = await manager._backup("before unified protected cost recovery")
                    await manager._verify_prior_backup(backup_id)
                    context(hass, entry)
                    check, check_journals = await assess_locked(hass, entry, importer, writer)
                    if check["digest"] != expected_digest or check_journals != old_journals:
                        raise ValueError("Recorder, journals or tariff changed during backup")
                    archive = f"unified_cost_archive_{plan['digest'][:24]}"
                    await store(hass, importer.mac, archive).async_save({
                        "originals": old_journals, "backup_id": backup_id,
                        "digest": plan["digest"],
                    })
                    saved = {
                        "status": "prepared", "backup_id": backup_id,
                        "plan": plan, "originals": old_journals, "archive": archive,
                        "rows_committed": 0,
                    }
                    await journal_store.async_save(saved)
                    current = await check_resume(hass, entry, importer, writer, saved)
                plan = saved["plan"]
                metadata = {
                    "statistic_id": writer.statistic_id, "source": DOMAIN,
                    "name": "PalPulse electricity cost", "unit_of_measurement": None,
                    "unit_class": None, "mean_type": StatisticMeanType.NONE,
                    "has_sum": True,
                }
                saved["status"] = "writing"
                await journal_store.async_save(saved)
                for offset in range(0, len(plan["rows"]), 12):
                    chunk = plan["rows"][offset:offset+12]
                    writes = [
                        {"start": datetime.fromtimestamp(item["start"], timezone.utc),
                         "sum": item["new_sum"], "state": item["new_state"]}
                        for item in chunk if not matches(
                            pair(current.get(item["start"])),
                            (item["new_sum"], item["new_state"]),
                        )
                    ]
                    if writes:
                        async_add_external_statistics(hass, metadata, writes)
                        await asyncio.wait_for(
                            get_instance(hass).async_block_till_done(), timeout=180,
                        )
                    try:
                        await asyncio.wait_for(
                            verify_batch(hass, writer.statistic_id, chunk, offset),
                            timeout=90,
                        )
                    except (ValueError, TimeoutError) as err:
                        saved["last_error"] = str(err) or (
                            f"Recorder read timed out in recovery batch {offset//12+1}"
                        )
                        await journal_store.async_save(saved)
                        _LOGGER.warning("PalPulse protected recovery paused: %s", saved["last_error"])
                        raise ValueError(saved["last_error"]) from err
                    saved["rows_committed"] = offset+len(chunk)
                    saved.pop("last_error", None)
                    await journal_store.async_save(saved)

                final = await check_resume(hass, entry, importer, writer, saved)
                if any(not matches(pair(final.get(r["start"])), (r["new_sum"], r["new_state"]))
                       for r in plan["rows"]):
                    raise ValueError("Final Recorder recovery verification failed")
                # Keep current free-cap/supply-day state, since the live tail
                # retains its recorded hourly charges. Do not discard new jobs.
                writer._sum = plan["new_writer_sum"]
                writer._unpriced_hours.difference_update(
                    r["start"] for r in plan["rows"] if r["source"] == "repriced"
                )
                writer._unpriced_hours.update(plan["unresolved_hours"])
                writer._error = None
                writer._missing_cost_repair_guidance = None
                await writer._store.async_save(writer._snapshot())
                for kind, original in saved["originals"].items():
                    await store(hass, importer.mac, kind).async_save({
                        **original, "status": "superseded",
                        "superseded_by": "unified_cost_recovery",
                        "superseded_backup": saved["backup_id"],
                        "superseded_digest": plan["digest"],
                    })
                saved["status"] = "complete"
                await journal_store.async_save(saved)
                return {
                    "applied": True, "backup_id": saved["backup_id"],
                    "message": "Protected recovery verified; both old journals archived. "
                               f"{len(plan['unresolved_hours'])} unpriceable hour(s) remain flagged.",
                }
    finally:
        active.pop(key, None)
